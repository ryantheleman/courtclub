from datetime import time

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User

from .models import Competition, Registration


class SignUpForm(UserCreationForm):
    email = forms.EmailField(required=True)
    first_name = forms.CharField(max_length=150, required=True, label="Your name")

    class Meta:
        model = User
        fields = ("username", "first_name", "email", "password1", "password2")


class CompetitionForm(forms.ModelForm):
    class Meta:
        model = Competition
        fields = (
            "name",
            "kind",
            "division",
            "skill_level",
            "venue",
            "start_date",
            "start_time",
            "courts",
            "hours_per_day",
            "available_days",
            "match_length_minutes",
            "rounds",
            "weeks",
            "games_per_week",
            "player_limit",
            "standings_mode",
            "signup_open",
        )
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "start_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "signup_open": forms.CheckboxInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["start_time"].initial = self.fields["start_time"].initial or time(9, 0)
        self.fields["venue"].required = False
        limits = {
            "courts": (1, 32),
            "hours_per_day": (1, 16),
            "available_days": (1, 7),
            "match_length_minutes": (15, 180),
            "rounds": (1, 50),
            "weeks": (1, 52),
            "games_per_week": (1, 100),
            "player_limit": (2, 128),
        }
        for field_name, (minimum, maximum) in limits.items():
            field = self.fields[field_name]
            field.min_value = minimum
            field.max_value = maximum
            field.widget.attrs.update({"min": minimum, "max": maximum})


class RegistrationForm(forms.ModelForm):
    class Meta:
        model = Registration
        fields = ("team_name", "player_one", "player_two")
        labels = {
            "team_name": "Team name",
            "player_one": "Player 1",
            "player_two": "Player 2 (optional for scramble)",
        }

    def __init__(self, *args, competition=None, **kwargs):
        super().__init__(*args, **kwargs)
        if competition and competition.division == Competition.Division.SCRAMBLE:
            self.fields.pop("team_name")
            self.fields.pop("player_two")
            self.fields["player_one"].label = "Your name"


class OrganizerRegistrationForm(forms.ModelForm):
    class Meta:
        model = Registration
        fields = ("user", "team_name", "player_one", "player_two")
        labels = {
            "user": "Account",
            "team_name": "Team name",
            "player_one": "Player 1",
            "player_two": "Player 2",
        }

    def __init__(self, *args, competition=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.competition = competition or self.instance.competition
        self.fields["user"].queryset = User.objects.order_by("username")
        if self.competition.division == Competition.Division.SCRAMBLE:
            self.fields.pop("team_name")
            self.fields.pop("player_two")
            self.fields["player_one"].label = "Player name"

    def clean_user(self):
        user = self.cleaned_data["user"]
        if Registration.objects.filter(
            competition=self.competition,
            user=user,
        ).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("This account is already registered in the competition.")
        return user


class ScoreForm(forms.Form):
    score_a = forms.IntegerField(min_value=0, label="Home score")
    score_b = forms.IntegerField(min_value=0, label="Away score")

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("score_a") == cleaned_data.get("score_b"):
            raise forms.ValidationError("Scores can’t be tied. Enter the final score with a winner.")
        return cleaned_data


class MatchScheduleForm(forms.Form):
    scheduled_at = forms.DateTimeField(
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")
    )
    court_number = forms.IntegerField(min_value=1, label="Court")

    def __init__(self, *args, max_courts, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["court_number"].max_value = max_courts
