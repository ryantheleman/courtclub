from io import BytesIO
from datetime import date, datetime, time

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import Q
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from .forms import CompetitionForm
from .models import Competition, Match, PlayerProfile, Registration
from .scheduling import create_schedule, round_robin


class RoundRobinTests(TestCase):
    def test_round_robin_pairs_each_team_once_even_with_odd_team_count(self):
        players = list(range(5))
        rounds = round_robin(players)
        pairs = [frozenset(pair) for round_pairs in rounds for pair in round_pairs]
        self.assertEqual(len(pairs), 10)
        self.assertEqual(len(set(pairs)), 10)


class CompetitionScheduleTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="organizer", password="strong-password")
        self.competition = Competition.objects.create(
            owner=self.user,
            name="Saturday Rally",
            start_date=date(2026, 12, 12),
            start_time=time(9),
            courts=2,
            hours_per_day=4,
            available_days=2,
            match_length_minutes=30,
            rounds=1,
            weeks=3,
            games_per_week=2,
        )
        for index in range(4):
            Registration.objects.create(
                competition=self.competition,
                user=User.objects.create_user(username=f"player{index}", password="strong-password"),
                team_name=f"Team {index}",
                player_one=f"Player {index}",
            )

    def test_schedule_creates_matches_within_court_capacity(self):
        count = create_schedule(self.competition)
        self.assertEqual(count, 6)
        self.assertEqual(Match.objects.filter(competition=self.competition).count(), 6)
        self.assertTrue(all(match.court_number <= self.competition.courts for match in self.competition.matches.all()))

    def test_schedule_update_is_idempotent(self):
        create_schedule(self.competition)
        self.assertEqual(create_schedule(self.competition), 0)
        self.assertEqual(self.competition.matches.count(), 6)

    def test_schedule_update_adds_new_team_games_and_keeps_existing_scores(self):
        create_schedule(self.competition)
        first_match = self.competition.matches.first()
        first_match.score_a = 11
        first_match.score_b = 7
        first_match.completed = True
        first_match.save()

        new_user = User.objects.create_user(username="lateplayer", password="strong-password")
        new_team = Registration.objects.create(
            competition=self.competition,
            user=new_user,
            team_name="Late Team",
            player_one="Late Player",
        )
        self.competition.weeks = 4
        self.competition.games_per_week = 6
        self.competition.save()

        self.assertEqual(create_schedule(self.competition), 4)
        self.assertEqual(self.competition.matches.count(), 10)
        first_match.refresh_from_db()
        self.assertEqual((first_match.score_a, first_match.score_b, first_match.completed), (11, 7, True))
        new_team_matches = self.competition.matches.filter(
            Q(team_a=new_team) | Q(team_b=new_team)
        )
        self.assertEqual(new_team_matches.count(), 4)
        self.assertEqual(create_schedule(self.competition), 0)

    def test_organizer_can_add_team_after_schedule_and_update_it_when_capacity_is_increased(self):
        create_schedule(self.competition)
        first_match = self.competition.matches.first()
        first_match.score_a = 11
        first_match.score_b = 7
        first_match.completed = True
        first_match.save()
        new_user = User.objects.create_user(username="lateplayer", password="strong-password")
        self.client.login(username="organizer", password="strong-password")

        response = self.client.post(
            reverse("registration_add", args=[self.competition.id]),
            {
                "user": new_user.id,
                "team_name": "Late Team",
                "player_one": "Late Player",
                "player_two": "",
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Team added, but new matches need more schedule capacity")
        registration = Registration.objects.get(competition=self.competition, user=new_user)
        self.assertEqual(self.competition.matches.count(), 6)
        first_match.refresh_from_db()
        self.assertEqual((first_match.score_a, first_match.score_b, first_match.completed), (11, 7, True))

        self.competition.weeks = 4
        self.competition.games_per_week = 6
        self.competition.save()
        response = self.client.post(
            reverse("schedule_generate", args=[self.competition.id]),
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Schedule updated with 4 new matches")
        self.assertEqual(
            self.competition.matches.filter(Q(team_a=registration) | Q(team_b=registration)).count(),
            4,
        )

    def test_admin_can_add_scramble_player_while_waiting_for_complete_group(self):
        self.competition.division = Competition.Division.SCRAMBLE
        self.competition.rounds = 2
        self.competition.save()
        self.assertEqual(create_schedule(self.competition), 2)

        new_user = User.objects.create_user(username="lateplayer", password="strong-password")
        self.client.login(username="organizer", password="strong-password")
        response = self.client.post(
            reverse("registration_add", args=[self.competition.id]),
            {
                "user": new_user.id,
                "player_one": "Late Player",
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        registration = Registration.objects.get(competition=self.competition, user=new_user)
        self.assertEqual(registration.team_name, "Late Player")
        self.assertEqual(self.competition.matches.count(), 2)
        self.assertContains(response, "3 more players")

    def test_score_tie_is_rejected(self):
        create_schedule(self.competition)
        match = self.competition.matches.first()
        match.score_a = 11
        match.score_b = 11
        with self.assertRaises(ValidationError):
            match.full_clean()

    def test_scramble_pairs_rotate_between_rounds(self):
        self.competition.division = Competition.Division.SCRAMBLE
        self.competition.rounds = 2
        self.competition.save()
        for index in range(4, 8):
            Registration.objects.create(
                competition=self.competition,
                user=User.objects.create_user(username=f"player{index}", password="strong-password"),
                team_name=f"Player {index}",
                player_one=f"Player {index}",
            )
        self.assertEqual(create_schedule(self.competition), 4)
        matches = list(self.competition.matches.order_by("round_number", "scheduled_at"))
        first_round_partners = {
            frozenset((match.team_a_id, match.team_a_partner_id)) for match in matches[:2]
        }
        second_round_partners = {
            frozenset((match.team_a_id, match.team_a_partner_id)) for match in matches[2:]
        }
        self.assertTrue(first_round_partners.isdisjoint(second_round_partners))

    def test_spectator_invite_shows_public_standings_but_cannot_change_scores(self):
        create_schedule(self.competition)
        match = self.competition.matches.first()
        self.client.post(reverse("join_by_code"), {"join_code": self.competition.join_code.lower()})
        self.client.get(reverse("join_competition", args=[self.competition.join_code]))

        response = self.client.get(reverse("competition_detail", args=[self.competition.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.competition.name)
        self.assertContains(response, match.team_a.team_name)

        response = self.client.post(
            reverse("match_score", args=[self.competition.id, match.id]),
            {"score_a": 11, "score_b": 8},
        )
        self.assertEqual(response.status_code, 404)

    def test_organizer_can_move_a_registered_account_to_another_roster(self):
        registration = self.competition.registrations.first()
        replacement = User.objects.create_user(username="replacement", password="strong-password")
        self.client.login(username="organizer", password="strong-password")

        response = self.client.post(
            reverse("registration_update", args=[self.competition.id, registration.id]),
            {
                "user": replacement.id,
                "team_name": "New team",
                "player_one": "New player",
                "player_two": "",
            },
        )
        self.assertRedirects(response, reverse("competition_detail", args=[self.competition.id]))
        registration.refresh_from_db()
        self.assertEqual(registration.user, replacement)
        self.assertEqual(registration.team_name, "New team")

    def test_organizer_score_update_refreshes_both_leaderboards(self):
        create_schedule(self.competition)
        self.client.login(username="organizer", password="strong-password")
        match = self.competition.matches.first()

        response = self.client.post(
            reverse("match_score", args=[self.competition.id, match.id]),
            {"score_a": 11, "score_b": 8},
        )
        self.assertRedirects(response, reverse("competition_detail", args=[self.competition.id]))
        response = self.client.get(
            reverse("competition_detail", args=[self.competition.id]),
            {"standings": "points"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "TOTAL POINTS")
        self.assertContains(response, "11 for")
        self.assertContains(response, "WINS &amp; LOSSES")

    def test_organizer_can_create_manual_match_with_notes(self):
        self.client.login(username="organizer", password="strong-password")
        entries = list(self.competition.registrations.order_by("id"))

        response = self.client.post(
            reverse("match_create", args=[self.competition.id]),
            {
                "team_a": entries[0].id,
                "team_b": entries[1].id,
                "round_number": 1,
                "week_number": 1,
                "scheduled_at": "2026-12-12T09:00",
                "court_number": 1,
                "notes": "Bring match balls",
            },
        )

        self.assertRedirects(response, reverse("competition_detail", args=[self.competition.id]))
        match = Match.objects.get(competition=self.competition)
        self.assertEqual(match.notes, "Bring match balls")
        self.assertEqual((match.team_a, match.team_b), (entries[0], entries[1]))

    def test_match_editor_rejects_court_conflicts_and_player_double_booking(self):
        self.client.login(username="organizer", password="strong-password")
        entries = list(self.competition.registrations.order_by("id"))
        match_data = {
            "team_a": entries[0].id,
            "team_b": entries[1].id,
            "round_number": 1,
            "week_number": 1,
            "scheduled_at": "2026-12-12T09:00",
            "court_number": 1,
            "notes": "",
        }
        self.client.post(reverse("match_create", args=[self.competition.id]), match_data)
        self.assertEqual(self.competition.matches.count(), 1)

        court_conflict = {
            **match_data,
            "team_a": entries[2].id,
            "team_b": entries[3].id,
        }
        response = self.client.post(
            reverse("match_create", args=[self.competition.id]),
            court_conflict,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "That court is already booked")
        self.assertEqual(self.competition.matches.count(), 1)

        player_conflict = {**court_conflict, "court_number": 2, "team_a": entries[0].id}
        response = self.client.post(
            reverse("match_create", args=[self.competition.id]),
            player_conflict,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already has a match at this time")
        self.assertEqual(self.competition.matches.count(), 1)

    def test_match_edit_is_owner_only_and_preserves_saved_score(self):
        create_schedule(self.competition)
        match = self.competition.matches.first()
        match.score_a = 11
        match.score_b = 7
        match.completed = True
        match.save()

        player = self.competition.registrations.first().user
        self.client.login(username=player.username, password="strong-password")
        edit_url = reverse("match_edit", args=[self.competition.id, match.id])
        self.assertEqual(self.client.get(edit_url).status_code, 404)

        self.client.login(username="organizer", password="strong-password")
        response = self.client.post(
            edit_url,
            {
                "team_a": match.team_a_id,
                "team_b": match.team_b_id,
                "round_number": match.round_number,
                "week_number": match.week_number,
                "scheduled_at": timezone.localtime(match.scheduled_at).strftime("%Y-%m-%dT%H:%M"),
                "court_number": match.court_number,
                "notes": "Updated by organizer",
            },
        )

        self.assertRedirects(response, reverse("competition_detail", args=[self.competition.id]))
        match.refresh_from_db()
        self.assertEqual((match.score_a, match.score_b, match.completed), (11, 7, True))
        self.assertEqual(match.notes, "Updated by organizer")

    def test_public_discovery_filters_by_area_and_lists_upcoming_matches(self):
        public_competition = Competition.objects.create(
            owner=self.user,
            name="Waco Public Rally",
            visibility=Competition.Visibility.PUBLIC,
            city="Waco",
            region="Texas",
            start_date=date(2026, 12, 12),
            start_time=time(9),
            courts=2,
            hours_per_day=4,
            available_days=2,
            match_length_minutes=30,
            rounds=1,
            weeks=3,
            games_per_week=2,
        )
        Competition.objects.create(
            owner=self.user,
            name="Dallas Public Rally",
            visibility=Competition.Visibility.PUBLIC,
            city="Dallas",
            region="Texas",
            start_date=date(2026, 12, 12),
            start_time=time(9),
        )
        entries = []
        for index in range(2):
            entries.append(
                Registration.objects.create(
                    competition=public_competition,
                    user=User.objects.create_user(
                        username=f"publicplayer{index}",
                        password="strong-password",
                    ),
                    team_name=f"Public team {index}",
                    player_one=f"Public player {index}",
                )
            )
        Match.objects.create(
            competition=public_competition,
            round_number=1,
            week_number=1,
            court_number=1,
            scheduled_at=timezone.make_aware(datetime.combine(date(2026, 12, 12), time(9))),
            team_a=entries[0],
            team_b=entries[1],
        )

        response = self.client.get(reverse("discover"), {"location": "Waco, Texas"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Waco Public Rally")
        self.assertContains(response, "Public team 0")
        self.assertNotContains(response, "Dallas Public Rally")
        self.assertNotContains(response, "Saturday Rally")
        self.assertContains(response, "Pickleball leagues &amp; tournaments")
        public_detail = self.client.get(
            reverse("competition_detail", args=[public_competition.id])
        )
        self.assertEqual(public_detail.status_code, 200)

    def test_home_page_guides_users_to_discover_and_their_leagues(self):
        response = self.client.get(reverse("dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Your next great game starts here.")
        self.assertContains(response, reverse("discover"))
        self.assertContains(response, "Browse public games")
        self.assertContains(response, "Across the pickleball map")
        self.assertContains(response, "The Villages")
        self.assertContains(response, "Brooklyn Bridge Park")
        self.assertNotContains(response, "EuroGames")
        self.assertContains(response, "CC BY-SA 4.0")
        self.assertNotContains(response, "Public competitions near")

    def test_private_competitions_require_invite_code_to_view_and_register(self):
        outsider = User.objects.create_user(username="outsider", password="strong-password")
        self.client.login(username=outsider.username, password="strong-password")
        detail_url = reverse("competition_detail", args=[self.competition.id])

        self.assertEqual(self.client.get(detail_url).status_code, 404)
        self.assertEqual(
            self.client.post(
                reverse("registration_create", args=[self.competition.id]),
                {"team_name": "Uninvited", "player_one": "Uninvited player", "player_two": ""},
            ).status_code,
            404,
        )

        response = self.client.post(
            reverse("join_by_code"),
            {"join_code": self.competition.join_code.lower()},
        )
        self.assertRedirects(response, detail_url)
        response = self.client.get(detail_url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, self.competition.join_code)

        response = self.client.post(
            reverse("registration_create", args=[self.competition.id]),
            {"team_name": "Invited team", "player_one": "Invited player", "player_two": ""},
        )
        self.assertRedirects(response, detail_url)
        self.assertTrue(
            Registration.objects.filter(
                competition=self.competition,
                user=outsider,
                team_name="Invited team",
            ).exists()
        )

    def test_public_competition_requires_city_for_local_discovery(self):
        form = CompetitionForm(
            data={
                "name": "Needs a city",
                "kind": Competition.Kind.LEAGUE,
                "division": Competition.Division.MIXED,
                "skill_level": Competition.Skill.BEGINNER,
                "venue": "",
                "city": "",
                "region": "Texas",
                "visibility": Competition.Visibility.PUBLIC,
                "start_date": "2026-12-12",
                "start_time": "09:00",
                "courts": 2,
                "hours_per_day": 4,
                "available_days": 2,
                "match_length_minutes": 30,
                "rounds": 1,
                "weeks": 3,
                "games_per_week": 2,
                "player_limit": 16,
                "standings_mode": Competition.StandingsMode.WINS,
                "signup_open": "on",
            }
        )

        self.assertFalse(form.is_valid())
        self.assertIn("city", form.errors)

    def test_organizer_can_create_public_competition_for_local_discovery(self):
        self.client.login(username="organizer", password="strong-password")
        response = self.client.post(
            reverse("competition_create"),
            {
                "name": "Temple Community League",
                "kind": Competition.Kind.LEAGUE,
                "division": Competition.Division.MIXED,
                "skill_level": Competition.Skill.BEGINNER,
                "venue": "Temple Rec Center",
                "city": "Temple",
                "region": "Texas",
                "visibility": Competition.Visibility.PUBLIC,
                "start_date": "2026-12-12",
                "start_time": "09:00",
                "courts": 2,
                "hours_per_day": 4,
                "available_days": 2,
                "match_length_minutes": 30,
                "rounds": 1,
                "weeks": 3,
                "games_per_week": 2,
                "player_limit": 16,
                "standings_mode": Competition.StandingsMode.WINS,
                "signup_open": "on",
            },
        )

        competition = Competition.objects.get(name="Temple Community League")
        self.assertRedirects(
            response,
            reverse("competition_detail", args=[competition.id]),
        )
        self.assertEqual(competition.visibility, Competition.Visibility.PUBLIC)
        self.assertEqual((competition.city, competition.region), ("Temple", "Texas"))

    def test_my_leagues_separates_joined_and_managed_competitions(self):
        self.client.login(username="organizer", password="strong-password")

        response = self.client.get(reverse("my_leagues"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Leagues you manage")
        self.assertContains(response, "Saturday Rally")
        self.assertContains(response, "Leagues you’ve joined")
        self.assertEqual(list(response.context["managed"]), [self.competition])
        self.assertEqual(list(response.context["joined"]), [])

        player = self.competition.registrations.first().user
        self.client.login(username=player.username, password="strong-password")
        response = self.client.get(reverse("my_leagues"))
        self.assertEqual(list(response.context["joined"]), [self.competition])
        self.assertEqual(list(response.context["managed"]), [])


class PlayerAccountTests(TestCase):
    def test_new_account_can_access_player_components_and_gets_a_profile(self):
        response = self.client.post(
            reverse("signup"),
            {
                "username": "newplayer",
                "first_name": "New",
                "last_name": "Player",
                "email": "newplayer@example.com",
                "password1": "TacoPickleball2026!",
                "password2": "TacoPickleball2026!",
            },
        )

        self.assertRedirects(response, reverse("dashboard"))
        user = User.objects.get(username="newplayer")
        self.assertTrue(PlayerProfile.objects.filter(user=user).exists())
        self.assertTrue(user.check_password("TacoPickleball2026!"))

        for route_name in ("dashboard", "discover", "my_leagues", "competition_create", "profile_settings"):
            with self.subTest(route_name=route_name):
                self.assertEqual(self.client.get(reverse(route_name)).status_code, 200)

        response = self.client.get(reverse("profile_settings"))
        self.assertContains(response, reverse("profile_settings"))
        response = self.client.get(reverse("password_change"))
        self.assertEqual(response.status_code, 200)
        response = self.client.post(
            reverse("password_change"),
            {
                "old_password": "TacoPickleball2026!",
                "new_password1": "CourtClubGames2026!Safe",
                "new_password2": "CourtClubGames2026!Safe",
            },
        )
        self.assertRedirects(response, reverse("profile_settings"))
        user.refresh_from_db()
        self.assertTrue(user.check_password("CourtClubGames2026!Safe"))
        self.assertEqual(self.client.get(reverse("profile_settings")).status_code, 200)

    def test_player_can_update_contact_preferences_and_persistent_profile_photo(self):
        user = User.objects.create_user(
            username="profileplayer",
            password="TacoPickleball2026!",
            first_name="Profile",
            email="old@example.com",
        )
        self.client.login(username=user.username, password="TacoPickleball2026!")
        photo_data = BytesIO()
        Image.new("RGBA", (900, 600), (30, 120, 80, 120)).save(photo_data, format="PNG")

        response = self.client.post(
            reverse("profile_settings"),
            {
                "first_name": "Updated",
                "last_name": "Player",
                "email": "updated@example.com",
                "phone": "+1 254 555 0100",
                "city": "Waco",
                "region": "Texas",
                "skill_level": Competition.Skill.INTERMEDIATE,
                "preferred_division": Competition.Division.MIXED,
                "profile_photo": SimpleUploadedFile(
                    "profile.png",
                    photo_data.getvalue(),
                    content_type="image/png",
                ),
            },
        )

        self.assertRedirects(response, reverse("profile_settings"))
        user.refresh_from_db()
        profile = PlayerProfile.objects.get(user=user)
        self.assertEqual((user.first_name, user.last_name, user.email), ("Updated", "Player", "updated@example.com"))
        self.assertEqual(profile.phone, "+1 254 555 0100")
        self.assertEqual((profile.city, profile.region), ("Waco", "Texas"))
        self.assertEqual(profile.skill_level, Competition.Skill.INTERMEDIATE)
        self.assertEqual(profile.preferred_division, Competition.Division.MIXED)
        self.assertIsNotNone(profile.profile_photo_data)

        photo_response = self.client.get(reverse("profile_photo"))
        self.assertEqual(photo_response.status_code, 200)
        self.assertEqual(photo_response["Content-Type"], "image/jpeg")
        self.assertTrue(photo_response.content.startswith(b"\xff\xd8"))
        with Image.open(BytesIO(photo_response.content)) as saved_image:
            self.assertLessEqual(max(saved_image.size), 512)

        self.client.post(
            reverse("profile_settings"),
            {
                "first_name": user.first_name,
                "last_name": user.last_name,
                "email": user.email,
                "phone": profile.phone,
                "city": profile.city,
                "region": profile.region,
                "skill_level": profile.skill_level,
                "preferred_division": profile.preferred_division,
                "remove_profile_photo": "on",
            },
        )
        profile.refresh_from_db()
        self.assertIsNone(profile.profile_photo_data)

    def test_account_and_photo_require_authentication(self):
        self.assertEqual(self.client.get(reverse("profile_settings")).status_code, 302)
        self.assertEqual(self.client.get(reverse("profile_photo")).status_code, 302)
