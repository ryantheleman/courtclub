from urllib.parse import quote_plus

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme

from .forms import (
    CompetitionForm,
    MatchForm,
    OrganizerRegistrationForm,
    PlayerProfileForm,
    RegistrationForm,
    ScoreForm,
    SignUpForm,
)
from .models import Competition, Match, PlayerProfile, Registration
from .scheduling import create_schedule


def signup(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    next_url = request.POST.get("next") or request.GET.get("next")
    form = SignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            user = form.save()
            PlayerProfile.objects.create(user=user)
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
def profile_settings(request):
    profile, _ = PlayerProfile.objects.get_or_create(user=request.user)
    form = PlayerProfileForm(
        request.POST or None,
        request.FILES or None,
        instance=profile,
        user=request.user,
    )
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            form.save()
        messages.success(request, "Your account details have been updated.")
        return redirect("profile_settings")
    return render(
        request,
        "tournaments/profile_settings.html",
        {"form": form, "profile": profile},
    )


@login_required
def profile_photo(request):
    profile = get_object_or_404(PlayerProfile, user=request.user)
    if not profile.profile_photo_data:
        raise Http404
    response = HttpResponse(bytes(profile.profile_photo_data), content_type="image/jpeg")
    response["Cache-Control"] = "private, no-store"
    return response


def dashboard(request):
    next_match = None
    if request.user.is_authenticated:
        next_match = (
            Match.objects.filter(scheduled_at__gte=timezone.now(), completed=False)
            .filter(
                Q(competition__owner=request.user)
                | Q(team_a__user=request.user)
                | Q(team_b__user=request.user)
                | Q(team_a_partner__user=request.user)
                | Q(team_b_partner__user=request.user)
            )
            .select_related("competition", "team_a", "team_b")
            .order_by("scheduled_at")
            .first()
        )
    return render(request, "tournaments/home.html", {"next_match": next_match})


def discover(request):
    location_query = request.GET.get("location", "").strip()[:100]
    kind_filter = request.GET.get("kind", "all")
    now = timezone.now()
    competitions = Competition.objects.filter(visibility=Competition.Visibility.PUBLIC).filter(
        Q(start_date__gte=timezone.localdate()) | Q(matches__scheduled_at__gte=now)
    ).distinct()
    if kind_filter in (Competition.Kind.LEAGUE, Competition.Kind.TOURNAMENT):
        competitions = competitions.filter(kind=kind_filter)
    else:
        kind_filter = "all"
    upcoming_matches = Match.objects.filter(
        competition__visibility=Competition.Visibility.PUBLIC,
        scheduled_at__gte=now,
    ).select_related("competition", "team_a", "team_b").order_by("scheduled_at")
    if location_query:
        competitions = _filter_by_location(competitions, location_query)
        upcoming_matches = _filter_by_location(upcoming_matches, location_query, "competition__")
    competitions = list(competitions.prefetch_related("registrations")[:12])
    upcoming_matches = list(upcoming_matches[:5])
    return render(
        request,
        "tournaments/discover.html",
        {
            "competitions": competitions,
            "competition_count": len(competitions),
            "upcoming_matches": upcoming_matches,
            "location_query": location_query,
            "kind_filter": kind_filter,
            "web_searches": [
                {
                    "label": "Pickleball leagues & tournaments",
                    "url": f"https://www.google.com/search?q=pickleball+leagues+tournaments+{quote_plus(location_query or 'near me')}",
                },
                {
                    "label": "Open play & nearby courts",
                    "url": f"https://www.google.com/maps/search/pickleball+courts+{quote_plus(location_query or 'near me')}",
                },
            ],
        },
    )


def _filter_by_location(queryset, location_query, prefix=""):
    for term in (part.strip() for part in location_query.split(",")):
        if term:
            queryset = queryset.filter(
                Q(**{f"{prefix}city__icontains": term})
                | Q(**{f"{prefix}region__icontains": term})
                | Q(**{f"{prefix}venue__icontains": term})
            )
    return queryset


@login_required
def my_leagues(request):
    managed = Competition.objects.filter(owner=request.user).prefetch_related("registrations", "matches")
    joined = Competition.objects.filter(registrations__user=request.user).exclude(owner=request.user).distinct()
    return render(
        request,
        "tournaments/my_leagues.html",
        {"managed": managed, "joined": joined, "competition_count": managed.count() + joined.count()},
    )


def _grant_competition_access(request, competition):
    competition_id = str(competition.id)
    accessible_competitions = request.session.get("accessible_competitions", [])
    if competition_id not in accessible_competitions:
        request.session["accessible_competitions"] = [*accessible_competitions, competition_id]
    request.session["spectator_competition"] = competition_id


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
    has_invite_access = str(competition.id) in request.session.get("accessible_competitions", [])
    has_legacy_spectator_pass = request.session.get("spectator_competition") == str(competition.id)
    if not (is_owner or is_player or competition.visibility == Competition.Visibility.PUBLIC or has_invite_access or has_legacy_spectator_pass):
        raise Http404
    return is_owner, is_player


def join_competition(request, join_code):
    competition = get_object_or_404(Competition, join_code=join_code.upper())
    _grant_competition_access(request, competition)
    return redirect("competition_detail", competition_id=competition.id)


def join_by_code(request):
    if request.method == "POST":
        join_code = request.POST.get("join_code", "").strip().upper()
        competition = Competition.objects.filter(join_code=join_code).first()
        if competition:
            _grant_competition_access(request, competition)
            return redirect("competition_detail", competition_id=competition.id)
        messages.error(request, "That join code wasn’t recognized. Check it with your organizer.")
    return redirect("dashboard")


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
            "organizer_registration_form": OrganizerRegistrationForm(competition=competition),
            "match_form": MatchForm(competition=competition),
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
    _competition_access(request, competition)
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
def registration_add(request, competition_id):
    competition = get_object_or_404(Competition, id=competition_id, owner=request.user)
    if request.method != "POST":
        return redirect("competition_detail", competition_id=competition.id)
    form = OrganizerRegistrationForm(request.POST, competition=competition)
    if competition.is_full:
        messages.error(request, "The competition has reached its team limit. Increase the limit in Settings first.")
    elif form.is_valid():
        registration = form.save(commit=False)
        registration.competition = competition
        if competition.division == Competition.Division.SCRAMBLE:
            registration.team_name = registration.player_one
        registration.save()
        if competition.matches.exists():
            try:
                match_count = create_schedule(competition)
                if match_count:
                    messages.success(
                        request,
                        f"Team added and {match_count} new match{'es' if match_count != 1 else ''} scheduled. "
                        "Existing matches and scores were kept.",
                    )
                elif competition.division == Competition.Division.SCRAMBLE:
                    players_waiting = competition.registrations.count() % 4
                    if players_waiting:
                        messages.success(
                            request,
                            f"Team added. Scramble matches use groups of four; "
                            f"{4 - players_waiting} more player{'s' if 4 - players_waiting != 1 else ''} "
                            "needed before the next group can be scheduled.",
                        )
                    else:
                        messages.success(request, "Team added. The existing schedule already covers every matchup.")
                else:
                    messages.success(request, "Team added. The existing schedule already covers every matchup.")
            except ValidationError as error:
                messages.warning(
                    request,
                    f"Team added, but new matches need more schedule capacity: {error.messages[0]}",
                )
        else:
            messages.success(request, "Team added to the competition.")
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
        has_existing_matches = competition.matches.exists()
        try:
            match_count = create_schedule(competition)
            if match_count and has_existing_matches:
                messages.success(
                    request,
                    f"Schedule updated with {match_count} new matches. Existing matches and scores were kept.",
                )
            elif match_count:
                messages.success(request, f"Schedule created with {match_count} matches.")
            else:
                messages.info(request, "The schedule is already up to date.")
        except ValidationError as error:
            messages.error(request, error.messages[0])
    return redirect("competition_detail", competition_id=competition.id)


@login_required
def match_create(request, competition_id):
    competition = get_object_or_404(Competition, id=competition_id, owner=request.user)
    if request.method == "POST":
        form = MatchForm(request.POST, competition=competition)
        if form.is_valid():
            match = form.save(commit=False)
            match.competition = competition
            match.save()
            messages.success(request, "Manual match added to the schedule.")
            return redirect("competition_detail", competition_id=competition.id)
        for error in form.non_field_errors():
            messages.error(request, error)
        for field in form:
            for error in field.errors:
                messages.error(request, f"{field.label}: {error}")
    return render(
        request,
        "tournaments/match_form.html",
        {
            "competition": competition,
            "form": form if request.method == "POST" else MatchForm(competition=competition),
            "page_title": "Add a match",
            "submit_label": "Add match",
        },
    )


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
def match_edit(request, competition_id, match_id):
    competition, match, is_owner = _get_match(request, competition_id, match_id)
    if not is_owner:
        raise Http404
    form = MatchForm(request.POST or None, instance=match, competition=competition)
    if request.method == "POST" and form.is_valid():
        updated_match = form.save(commit=False)
        updated_match.competition = competition
        updated_match.save()
        messages.success(request, "Match details updated.")
        return redirect("competition_detail", competition_id=competition.id)
    if request.method == "POST":
        for error in form.non_field_errors():
            messages.error(request, error)
        for field in form:
            for error in field.errors:
                messages.error(request, f"{field.label}: {error}")
    return render(
        request,
        "tournaments/match_form.html",
        {
            "competition": competition,
            "match": match,
            "form": form,
            "page_title": "Edit match",
            "submit_label": "Save match",
        },
    )
