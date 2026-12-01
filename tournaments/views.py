from datetime import datetime, timedelta

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from .forms import (
    CompetitionForm,
    MatchScheduleForm,
    OrganizerRegistrationForm,
    RegistrationForm,
    ScoreForm,
    SignUpForm,
)
from .models import Competition, Match, Registration
from .scheduling import create_schedule


def signup(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    next_url = request.POST.get("next") or request.GET.get("next")
    form = SignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, "Your account is ready. Let’s get you on the court.")
        if next_url and url_has_allowed_host_and_scheme(
            next_url,
            allowed_hosts={request.get_host()},
            require_https=request.is_secure(),
        ):
            return redirect(next_url)
        return redirect("dashboard")
    return render(request, "registration/signup.html", {"form": form, "next": next_url})


@login_required
def dashboard(request):
    managed = Competition.objects.filter(owner=request.user).prefetch_related("registrations", "matches")
    joined = Competition.objects.filter(registrations__user=request.user).exclude(owner=request.user).distinct()
    return render(
        request,
        "tournaments/dashboard.html",
        {"managed": managed, "joined": joined, "competition_count": managed.count() + joined.count()},
    )


@login_required
def competition_create(request):
    form = CompetitionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        competition = form.save(commit=False)
        competition.owner = request.user
        competition.save()
        messages.success(request, "Your competition is ready. Share the join code to invite players.")
        return redirect("competition_detail", competition_id=competition.id)
    return render(
        request,
        "tournaments/competition_form.html",
        {"form": form, "page_title": "Create a competition", "submit_label": "Create competition"},
    )


def _competition_access(request, competition):
    is_owner = request.user.is_authenticated and competition.owner_id == request.user.id
    is_player = request.user.is_authenticated and competition.registrations.filter(user=request.user).exists()
    has_spectator_pass = request.session.get("spectator_competition") == str(competition.id)
    if not (is_owner or is_player or has_spectator_pass):
        raise Http404
    return is_owner, is_player


def join_competition(request, join_code):
    competition = get_object_or_404(Competition, join_code=join_code.upper())
    request.session["spectator_competition"] = str(competition.id)
    return redirect("competition_detail", competition_id=competition.id)


def join_by_code(request):
    if request.method == "POST":
        join_code = request.POST.get("join_code", "").strip().upper()
        competition = Competition.objects.filter(join_code=join_code).first()
        if competition:
            request.session["spectator_competition"] = str(competition.id)
            return redirect("competition_detail", competition_id=competition.id)
        messages.error(request, "That join code wasn’t recognized. Check it with your organizer.")
    return redirect("dashboard" if request.user.is_authenticated else "login")


def competition_detail(request, competition_id):
    competition = get_object_or_404(Competition, id=competition_id)
    is_owner, is_player = _competition_access(request, competition)
    registrations = list(competition.registrations.select_related("user"))
    matches = list(
        competition.matches.select_related("team_a", "team_b", "team_a_partner", "team_b_partner")
    )

    stats = {
        entry.id: {"entry": entry, "played": 0, "wins": 0, "losses": 0, "points": 0, "against": 0}
        for entry in registrations
    }
    for match in matches:
        if not match.completed:
            continue
        side_a = [stats[entry.id] for entry in match.side_a_entries]
        side_b = [stats[entry.id] for entry in match.side_b_entries]
        for row in side_a:
            row["played"] += 1
            row["points"] += match.score_a
            row["against"] += match.score_b
        for row in side_b:
            row["played"] += 1
            row["points"] += match.score_b
            row["against"] += match.score_a
        if match.score_a > match.score_b:
            for row in side_a:
                row["wins"] += 1
            for row in side_b:
                row["losses"] += 1
        else:
            for row in side_b:
                row["wins"] += 1
            for row in side_a:
                row["losses"] += 1
    wins_table = [
        dict(row)
        for row in sorted(
            stats.values(),
            key=lambda row: (
                -row["wins"],
                row["losses"],
                -(row["points"] - row["against"]),
                row["entry"].team_name.lower(),
            ),
        )
    ]
    points_table = [
        dict(row)
        for row in sorted(
            stats.values(),
            key=lambda row: (
                -row["points"],
                -(row["points"] - row["against"]),
                row["entry"].team_name.lower(),
            ),
        )
    ]
    selected_standings = request.GET.get("standings", competition.standings_mode)
    if selected_standings not in (Competition.StandingsMode.WINS, Competition.StandingsMode.POINTS):
        selected_standings = competition.standings_mode
    primary_table, secondary_table = (
        (points_table, wins_table)
        if selected_standings == Competition.StandingsMode.POINTS
        else (wins_table, points_table)
    )
    primary_label, secondary_label = (
        ("TOTAL POINTS", "WINS & LOSSES")
        if selected_standings == Competition.StandingsMode.POINTS
        else ("WINS & LOSSES", "TOTAL POINTS")
    )
    for row in primary_table:
        row["metric"] = str(row["points"]) if selected_standings == Competition.StandingsMode.POINTS else f"{row['wins']}–{row['losses']}"
        row["detail"] = (
            f"{row['points']} for · {row['against']} against"
            if selected_standings == Competition.StandingsMode.POINTS
            else f"{row['played']} played"
        )
    for row in secondary_table:
        points_mode = selected_standings != Competition.StandingsMode.POINTS
        row["metric"] = str(row["points"]) if points_mode else f"{row['wins']}–{row['losses']}"
        row["detail"] = (
            f"{row['points']} for · {row['against']} against"
            if points_mode
            else f"{row['played']} played"
        )
    registration_forms = [
        (entry, OrganizerRegistrationForm(instance=entry, competition=competition))
        for entry in registrations
    ]
    my_registration = next((entry for entry in registrations if request.user.is_authenticated and entry.user_id == request.user.id), None)
    return render(
        request,
        "tournaments/competition_detail.html",
        {
            "competition": competition,
            "is_owner": is_owner,
            "is_player": is_player,
            "registrations": registrations,
            "matches": matches,
            "wins_table": wins_table,
            "points_table": points_table,
            "my_registration": my_registration,
            "registration_form": RegistrationForm(competition=competition),
            "registration_forms": registration_forms,
            "selected_standings": selected_standings,
            "primary_table": primary_table,
            "secondary_table": secondary_table,
            "primary_label": primary_label,
            "secondary_label": secondary_label,
            "share_url": request.build_absolute_uri(f"/join/{competition.join_code}/"),
        },
    )


@login_required
def competition_edit(request, competition_id):
    competition = get_object_or_404(Competition, id=competition_id, owner=request.user)
    form = CompetitionForm(request.POST or None, instance=competition)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Competition settings updated.")
        return redirect("competition_detail", competition_id=competition.id)
    return render(
        request,
        "tournaments/competition_form.html",
        {"form": form, "page_title": "Competition settings", "submit_label": "Save changes", "competition": competition},
    )


@login_required
def registration_create(request, competition_id):
    competition = get_object_or_404(Competition, id=competition_id)
    if request.method != "POST":
        return redirect("competition_detail", competition_id=competition.id)
    form = RegistrationForm(request.POST, competition=competition)
    if not competition.signup_open:
        messages.error(request, "Registration is closed for this competition.")
    elif competition.is_full:
        messages.error(request, "This competition is full.")
    elif competition.registrations.filter(user=request.user).exists():
        messages.info(request, "You’re already registered.")
    elif competition.matches.exists():
        messages.error(request, "Registration closes after the schedule is generated.")
    elif form.is_valid():
        registration = form.save(commit=False)
        registration.competition = competition
        registration.user = request.user
        if competition.division == Competition.Division.SCRAMBLE:
            registration.team_name = registration.player_one
        registration.save()
        messages.success(request, "You’re in! Your team has been added.")
    else:
        for error in form.errors.values():
            messages.error(request, " ".join(error))
    return redirect("competition_detail", competition_id=competition.id)


@login_required
def registration_update(request, competition_id, registration_id):
    competition = get_object_or_404(Competition, id=competition_id, owner=request.user)
    registration = get_object_or_404(Registration, id=registration_id, competition=competition)
    if request.method == "POST":
        form = OrganizerRegistrationForm(request.POST, instance=registration, competition=competition)
        if form.is_valid():
            updated_registration = form.save(commit=False)
            if competition.division == Competition.Division.SCRAMBLE:
                updated_registration.team_name = updated_registration.player_one
            updated_registration.save()
            messages.success(request, "Team roster updated.")
        else:
            messages.error(request, "Please check the team details and try again.")
    return redirect("competition_detail", competition_id=competition.id)


@login_required
def schedule_generate(request, competition_id):
    competition = get_object_or_404(Competition, id=competition_id, owner=request.user)
    if request.method == "POST":
        try:
            match_count = create_schedule(competition)
            messages.success(request, f"Schedule created with {match_count} matches.")
        except ValidationError as error:
            messages.error(request, error.messages[0])
    return redirect("competition_detail", competition_id=competition.id)


def _get_match(request, competition_id, match_id):
    competition = get_object_or_404(Competition, id=competition_id)
    match = get_object_or_404(
        Match.objects.select_related("team_a", "team_b", "team_a_partner", "team_b_partner"),
        id=match_id,
        competition=competition,
    )
    is_owner = request.user.is_authenticated and competition.owner_id == request.user.id
    is_player = request.user.is_authenticated and Registration.objects.filter(
        id__in=[
            match.team_a_id,
            match.team_b_id,
            match.team_a_partner_id,
            match.team_b_partner_id,
        ],
        user=request.user,
    ).exists()
    if not (is_owner or is_player):
        raise Http404
    return competition, match, is_owner


def match_score(request, competition_id, match_id):
    competition, match, is_owner = _get_match(request, competition_id, match_id)
    if request.method == "POST":
        form = ScoreForm(request.POST)
        if form.is_valid():
            match.score_a = form.cleaned_data["score_a"]
            match.score_b = form.cleaned_data["score_b"]
            match.completed = True
            match.save()
            messages.success(request, "Final score saved. Standings are up to date.")
        else:
            for error in form.non_field_errors():
                messages.error(request, error)
            for field in form:
                for error in field.errors:
                    messages.error(request, error)
    return redirect("competition_detail", competition_id=competition.id)


@login_required
def match_schedule(request, competition_id, match_id):
    competition, match, is_owner = _get_match(request, competition_id, match_id)
    if not is_owner:
        raise Http404
    if request.method == "POST":
        form = MatchScheduleForm(request.POST, max_courts=competition.courts)
        if form.is_valid():
            new_time = form.cleaned_data["scheduled_at"]
            if timezone.is_naive(new_time):
                new_time = timezone.make_aware(new_time, timezone.get_current_timezone())
            local_time = timezone.localtime(new_time)
            day_offset = (local_time.date() - competition.start_date).days
            if competition.kind == Competition.Kind.LEAGUE:
                week_offset, day_in_week = divmod(day_offset, 7)
                date_is_available = (
                    0 <= week_offset < competition.weeks and day_in_week < competition.available_days
                )
            else:
                date_is_available = 0 <= day_offset < competition.available_days
            opening = timezone.make_aware(
                datetime.combine(local_time.date(), competition.start_time),
                timezone.get_current_timezone(),
            )
            closing = opening + timedelta(hours=competition.hours_per_day)
            duration = timedelta(minutes=competition.match_length_minutes)
            if not date_is_available or new_time < opening or new_time + duration > closing:
                messages.error(request, "Choose an available competition day and a time within court hours.")
                return redirect("competition_detail", competition_id=competition.id)
            conflict = Match.objects.filter(
                competition=competition,
                scheduled_at__lt=new_time + duration,
                scheduled_at__gt=new_time - duration,
                court_number=form.cleaned_data["court_number"],
            ).exclude(id=match.id).exists()
            if conflict:
                messages.error(request, "That court is already booked at this time.")
            else:
                match.scheduled_at = new_time
                match.court_number = form.cleaned_data["court_number"]
                match.save(update_fields=["scheduled_at", "court_number"])
                messages.success(request, "Match time and court updated.")
        else:
            messages.error(request, "Enter a valid match time and court number.")
    return redirect("competition_detail", competition_id=competition.id)
