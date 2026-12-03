from datetime import datetime, time, timedelta
from io import BytesIO

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from django.db.models import Q
from django.utils import timezone
from PIL import Image, ImageOps

from .models import Competition, Match, PlayerProfile, Registration


class SignUpForm(UserCreationForm):
    email = forms.EmailField(required=True)
    first_name = forms.CharField(max_length=150, required=True, label="Your name")
    last_name = forms.CharField(max_length=150, required=False, label="Last name")

    class Meta:
        model = User
        fields = ("username", "first_name", "last_name", "email", "password1", "password2")


class PlayerProfileForm(forms.ModelForm):
    first_name = forms.CharField(max_length=150, required=True, label="First name")
    last_name = forms.CharField(max_length=150, required=False, label="Last name")
    email = forms.EmailField(required=True)
    profile_photo = forms.ImageField(required=False, widget=forms.ClearableFileInput(attrs={"accept": "image/*"}))
    remove_profile_photo = forms.BooleanField(required=False, label="Remove current photo")

    class Meta:
        model = PlayerProfile
        fields = ("phone", "city", "region", "skill_level", "preferred_division")
        labels = {
            "phone": "Phone number",
            "city": "Home city",
            "region": "State / region",
            "skill_level": "Skill level",
            "preferred_division": "Preferred division",
        }
        widgets = {
            "phone": forms.TextInput(attrs={"type": "tel", "autocomplete": "tel"}),
            "city": forms.TextInput(attrs={"autocomplete": "address-level2"}),
            "region": forms.TextInput(attrs={"autocomplete": "address-level1"}),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["first_name"].initial = user.first_name
        self.fields["last_name"].initial = user.last_name
        self.fields["email"].initial = user.email
        self.fields["phone"].required = False
        self.fields["city"].required = False
        self.fields["region"].required = False
        self.fields["skill_level"].required = False
        self.fields["preferred_division"].required = False
        self.fields["profile_photo"].help_text = "Optional. Images are resized before saving; maximum upload size is 5 MB."
        self.order_fields(
            (
                "first_name",
                "last_name",
                "email",
                "phone",
                "city",
                "region",
                "skill_level",
                "preferred_division",
                "profile_photo",
                "remove_profile_photo",
            )
        )

    def clean_profile_photo(self):
        photo = self.cleaned_data.get("profile_photo")
        if photo is None:
            return None
        if photo.size > 5 * 1024 * 1024:
            raise forms.ValidationError("Choose a photo smaller than 5 MB.")
        with Image.open(photo) as image:
            if image.width * image.height > 40_000_000:
                raise forms.ValidationError("Choose an image with fewer than 40 million pixels.")
        photo.seek(0)
        return photo

    def save(self, commit=True):
        profile = super().save(commit=False)
        profile.user = self.user

        photo = self.cleaned_data.get("profile_photo")
        if photo is not None:
            with Image.open(photo) as source:
                image = ImageOps.exif_transpose(source)
                image.thumbnail((512, 512))
                if "A" in image.getbands():
                    foreground = image.convert("RGBA")
                    background = Image.new("RGB", foreground.size, "white")
                    background.paste(foreground, mask=foreground.getchannel("A"))
                    image = background
                else:
                    image = image.convert("RGB")
                output = BytesIO()
                image.save(output, format="JPEG", quality=85, optimize=True)
                profile.profile_photo_data = output.getvalue()
        elif self.cleaned_data.get("remove_profile_photo"):
            profile.profile_photo_data = None

        if commit:
            self.user.first_name = self.cleaned_data["first_name"]
            self.user.last_name = self.cleaned_data["last_name"]
            self.user.email = self.cleaned_data["email"]
            self.user.save(update_fields=("first_name", "last_name", "email"))
            profile.save()
        return profile


class CompetitionForm(forms.ModelForm):
    class Meta:
        model = Competition
        fields = (
            "name",
            "kind",
            "division",
            "skill_level",
            "venue",
            "city",
            "region",
            "visibility",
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

    def clean(self):
        cleaned_data = super().clean()
        if (
            cleaned_data.get("visibility") == Competition.Visibility.PUBLIC
            and not cleaned_data.get("city")
        ):
            self.add_error("city", "Add a city so local players can find this public competition.")
        return cleaned_data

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


class MatchForm(forms.ModelForm):
    class Meta:
        model = Match
        fields = (
            "team_a",
            "team_b",
            "team_a_partner",
            "team_b_partner",
            "round_number",
            "week_number",
            "scheduled_at",
            "court_number",
            "notes",
        )
        widgets = {
            "scheduled_at": forms.DateTimeInput(
                attrs={"type": "datetime-local"},
                format="%Y-%m-%dT%H:%M",
            ),
            "notes": forms.TextInput(attrs={"maxlength": 280, "placeholder": "Optional match details"}),
        }
        labels = {
            "team_a": "Team A",
            "team_b": "Team B",
            "team_a_partner": "Partner on side A",
            "team_b_partner": "Partner on side B",
            "round_number": "Round",
            "week_number": "Week",
            "scheduled_at": "Date and time",
            "court_number": "Court",
            "notes": "Match notes",
        }

    def __init__(self, *args, competition, **kwargs):
        super().__init__(*args, **kwargs)
        self.competition = competition
        entries = Registration.objects.filter(competition=competition).order_by("team_name")
        for field_name in ("team_a", "team_b", "team_a_partner", "team_b_partner"):
            self.fields[field_name].queryset = entries
            self.fields[field_name].empty_label = "Choose a team"
        self.fields["team_a_partner"].required = competition.division == Competition.Division.SCRAMBLE
        self.fields["team_b_partner"].required = competition.division == Competition.Division.SCRAMBLE
        self.fields["round_number"].min_value = 1
        self.fields["round_number"].max_value = competition.rounds
        self.fields["week_number"].min_value = 1
        self.fields["week_number"].max_value = (
            competition.weeks if competition.kind == Competition.Kind.LEAGUE else competition.rounds
        )
        self.fields["court_number"].min_value = 1
        self.fields["court_number"].max_value = competition.courts
        for field_name in ("round_number", "week_number", "court_number"):
            field = self.fields[field_name]
            field.widget.attrs.update({"min": field.min_value, "max": field.max_value})
        if competition.division != Competition.Division.SCRAMBLE:
            self.fields.pop("team_a_partner")
            self.fields.pop("team_b_partner")
        if competition.kind == Competition.Kind.TOURNAMENT:
            self.fields["week_number"].widget = forms.HiddenInput()
            self.fields["week_number"].initial = self.instance.week_number or 1
        if not self.instance.pk:
            start = datetime.combine(competition.start_date, competition.start_time)
            self.initial.setdefault(
                "scheduled_at",
                timezone.make_aware(start, timezone.get_current_timezone()),
            )
            self.initial.setdefault("court_number", 1)
            self.initial.setdefault("round_number", 1)
            self.initial.setdefault("week_number", 1)

    def clean(self):
        cleaned_data = super().clean()
        if self.competition.kind == Competition.Kind.TOURNAMENT:
            cleaned_data["week_number"] = cleaned_data.get("round_number")

        scheduled_at = cleaned_data.get("scheduled_at")
        court_number = cleaned_data.get("court_number")
        if scheduled_at is None or court_number is None:
            return cleaned_data

        local_time = timezone.localtime(scheduled_at)
        day_offset = (local_time.date() - self.competition.start_date).days
        if self.competition.kind == Competition.Kind.LEAGUE:
            week_offset, day_in_week = divmod(day_offset, 7)
            date_is_available = (
                0 <= week_offset < self.competition.weeks
                and day_in_week < self.competition.available_days
            )
            if cleaned_data.get("week_number") != week_offset + 1:
                self.add_error("week_number", "Choose a date in the selected league week.")
        else:
            date_is_available = 0 <= day_offset < self.competition.available_days
        opening = timezone.make_aware(
            datetime.combine(local_time.date(), self.competition.start_time),
            timezone.get_current_timezone(),
        )
        duration = timedelta(minutes=self.competition.match_length_minutes)
        if (
            not date_is_available
            or scheduled_at < opening
            or scheduled_at + duration > opening + timedelta(hours=self.competition.hours_per_day)
        ):
            self.add_error("scheduled_at", "Choose an available competition day and a time within court hours.")

        registration_ids = {
            cleaned_data[field_name].id
            for field_name in ("team_a", "team_b", "team_a_partner", "team_b_partner")
            if cleaned_data.get(field_name) is not None
        }
        if len(registration_ids) != sum(
            cleaned_data.get(field_name) is not None
            for field_name in ("team_a", "team_b", "team_a_partner", "team_b_partner")
        ):
            self.add_error(None, "A player or team cannot appear twice in the same match.")

        conflict_window = Match.objects.filter(
            competition=self.competition,
            scheduled_at__lt=scheduled_at + duration,
            scheduled_at__gt=scheduled_at - duration,
        ).exclude(pk=self.instance.pk)
        if conflict_window.filter(court_number=court_number).exists():
            self.add_error("court_number", "That court is already booked during this match.")
        if registration_ids and conflict_window.filter(
            Q(team_a_id__in=registration_ids)
            | Q(team_b_id__in=registration_ids)
            | Q(team_a_partner_id__in=registration_ids)
            | Q(team_b_partner_id__in=registration_ids)
        ).exists():
            self.add_error(None, "A selected team or player already has a match at this time.")
        return cleaned_data
