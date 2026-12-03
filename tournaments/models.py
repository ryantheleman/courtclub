import secrets
import string
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


def create_join_code():
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(6))


class Competition(models.Model):
    class Kind(models.TextChoices):
        LEAGUE = "league", "Season league"
        TOURNAMENT = "tournament", "One-day tournament"

    class Visibility(models.TextChoices):
        PRIVATE = "private", "Private — invite code only"
        PUBLIC = "public", "Public — discoverable by location"

    class Division(models.TextChoices):
        WOMENS = "womens", "Women’s doubles"
        MENS = "mens", "Men’s doubles"
        MIXED = "mixed", "Mixed doubles"
        SCRAMBLE = "scramble", "Scramble"

    class Skill(models.TextChoices):
        BEGINNER = "beginner", "Beginner"
        INTERMEDIATE = "intermediate", "Intermediate"
        ADVANCED = "advanced", "Advanced"

    class StandingsMode(models.TextChoices):
        WINS = "wins", "Wins & losses"
        POINTS = "points", "Total points"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="managed_competitions")
    name = models.CharField(max_length=100)
    venue = models.CharField(max_length=120, blank=True)
    city = models.CharField(max_length=80, blank=True)
    region = models.CharField(max_length=80, blank=True, verbose_name="State / region")
    visibility = models.CharField(
        max_length=8,
        choices=Visibility.choices,
        default=Visibility.PRIVATE,
    )
    kind = models.CharField(max_length=12, choices=Kind.choices, default=Kind.LEAGUE)
    division = models.CharField(max_length=12, choices=Division.choices, default=Division.MIXED)
    skill_level = models.CharField(max_length=12, choices=Skill.choices, default=Skill.BEGINNER)
    start_date = models.DateField()
    start_time = models.TimeField()
    courts = models.PositiveSmallIntegerField(default=4)
    hours_per_day = models.PositiveSmallIntegerField(default=4)
    available_days = models.PositiveSmallIntegerField(default=1)
    match_length_minutes = models.PositiveSmallIntegerField(default=30)
    rounds = models.PositiveSmallIntegerField(default=3)
    weeks = models.PositiveSmallIntegerField(default=4)
    games_per_week = models.PositiveSmallIntegerField(default=2)
    player_limit = models.PositiveSmallIntegerField(default=16)
    standings_mode = models.CharField(max_length=8, choices=StandingsMode.choices, default=StandingsMode.WINS)
    join_code = models.CharField(max_length=6, unique=True, default=create_join_code, editable=False)
    signup_open = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["start_date", "start_time"]

    def __str__(self):
        return self.name

    @property
    def duration_label(self):
        if self.kind == self.Kind.LEAGUE:
            return f"{self.weeks} weeks"
        return f"{self.available_days} day{'s' if self.available_days != 1 else ''}"

    @property
    def is_full(self):
        return self.registrations.count() >= self.player_limit


class PlayerProfile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="player_profile")
    phone = models.CharField(max_length=32, blank=True)
    city = models.CharField(max_length=80, blank=True)
    region = models.CharField(max_length=80, blank=True, verbose_name="State / region")
    skill_level = models.CharField(max_length=12, choices=Competition.Skill.choices, blank=True)
    preferred_division = models.CharField(max_length=12, choices=Competition.Division.choices, blank=True)
    # Store small, resized avatars in PostgreSQL so Render's ephemeral filesystem cannot discard them.
    profile_photo_data = models.BinaryField(null=True, blank=True, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.username}'s player profile"


class Registration(models.Model):
    competition = models.ForeignKey(Competition, on_delete=models.CASCADE, related_name="registrations")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="pickleball_registrations")
    team_name = models.CharField(max_length=80)
    player_one = models.CharField(max_length=80)
    player_two = models.CharField(max_length=80, blank=True)
    registered_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["team_name"]
        constraints = [
            models.UniqueConstraint(fields=["competition", "user"], name="one_entry_per_user_per_competition"),
        ]

    def __str__(self):
        return self.team_name

    @property
    def roster(self):
        return " & ".join(name for name in (self.player_one, self.player_two) if name)


class Match(models.Model):
    competition = models.ForeignKey(Competition, on_delete=models.CASCADE, related_name="matches")
    round_number = models.PositiveSmallIntegerField()
    week_number = models.PositiveSmallIntegerField(default=1)
    court_number = models.PositiveSmallIntegerField()
    scheduled_at = models.DateTimeField()
    team_a = models.ForeignKey(Registration, on_delete=models.CASCADE, related_name="matches_as_a")
    team_b = models.ForeignKey(Registration, on_delete=models.CASCADE, related_name="matches_as_b")
    team_a_partner = models.ForeignKey(
        Registration, on_delete=models.CASCADE, related_name="scramble_matches_as_a", null=True, blank=True
    )
    team_b_partner = models.ForeignKey(
        Registration, on_delete=models.CASCADE, related_name="scramble_matches_as_b", null=True, blank=True
    )
    score_a = models.PositiveSmallIntegerField(null=True, blank=True)
    score_b = models.PositiveSmallIntegerField(null=True, blank=True)
    completed = models.BooleanField(default=False)
    notes = models.CharField(max_length=280, blank=True)

    class Meta:
        ordering = ["scheduled_at", "court_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["competition", "scheduled_at", "court_number"],
                name="one_match_per_court_at_a_time",
            ),
        ]

    def __str__(self):
        return f"{self.team_a} vs {self.team_b}"

    def clean(self):
        players = [player_id for player_id in (
            self.team_a_id, self.team_b_id, self.team_a_partner_id, self.team_b_partner_id
        ) if player_id is not None]
        if len(players) != len(set(players)):
            raise ValidationError("A player cannot appear twice in the same match.")
        if self.competition_id and any(
            registration.competition_id != self.competition_id
            for registration in Registration.objects.filter(id__in=players)
        ):
            raise ValidationError("All match players must be registered in this competition.")
        if self.score_a is not None and self.score_b is not None and self.score_a == self.score_b:
            raise ValidationError("Pickleball matches need a winner. Scores cannot be tied.")

    @property
    def side_a_entries(self):
        return [entry for entry in (self.team_a, self.team_a_partner) if entry is not None]

    @property
    def side_b_entries(self):
        return [entry for entry in (self.team_b, self.team_b_partner) if entry is not None]

    @property
    def side_a_name(self):
        return " & ".join(entry.player_one for entry in self.side_a_entries) if self.team_a_partner_id else self.team_a.team_name

    @property
    def side_b_name(self):
        return " & ".join(entry.player_one for entry in self.side_b_entries) if self.team_b_partner_id else self.team_b.team_name

    @property
    def winner(self):
        if not self.completed or self.score_a is None or self.score_b is None:
            return None
        return self.team_a if self.score_a > self.score_b else self.team_b
