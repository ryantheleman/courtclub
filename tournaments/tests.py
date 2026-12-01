from datetime import date, time

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from .models import Competition, Match, Registration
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

    def test_schedule_cannot_be_generated_twice(self):
        create_schedule(self.competition)
        with self.assertRaises(ValidationError):
            create_schedule(self.competition)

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
