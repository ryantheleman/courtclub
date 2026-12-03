from datetime import datetime, timedelta

from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import Competition, Match, Registration


def scramble_round_robin(entrants, rounds):
    """Rotate partners each round and assign each complete four-player group to one match."""
    all_players = list(entrants)
    complete_player_count = len(all_players) - len(all_players) % 4
    players = all_players[:complete_player_count]
    if not players:
        return []

    pair_rounds = []
    for _ in range(rounds):
        pairs = []
        for index in range(0, len(players), 4):
            player_a, partner_a, player_b, partner_b = players[index:index + 4]
            pairs.append((player_a, player_b, partner_a, partner_b))
        pair_rounds.append(pairs)
        players = [players[-1], *players[:-1]]
    return pair_rounds


def round_robin(entrants):
    """Return unique round-robin pairings in rounds, adding a bye for odd fields."""
    players = list(entrants)
    if len(players) < 2:
        return []
    if len(players) % 2:
        players.append(None)

    rounds = []
    for _ in range(len(players) - 1):
        pairs = []
        for index in range(len(players) // 2):
            first, second = players[index], players[-(index + 1)]
            if first is not None and second is not None:
                pairs.append((first, second))
        rounds.append(pairs)
        players = [players[0], players[-1], *players[1:-1]]
    return rounds


def _expected_matchups(competition, entrants):
    if competition.division == Competition.Division.SCRAMBLE:
        pair_rounds = scramble_round_robin(entrants, competition.rounds)
        if not pair_rounds or not any(pair_rounds):
            raise ValidationError("Scramble needs at least four registered players before you can build a schedule.")
        return [
            (round_number, pairing)
            for round_number, pairs in enumerate(pair_rounds, start=1)
            for pairing in pairs
        ]

    pair_rounds = round_robin(entrants)
    if not pair_rounds:
        raise ValidationError("At least two registered teams are needed to build a schedule.")

    if competition.kind == Competition.Kind.LEAGUE:
        return [
            (round_number, pairing)
            for round_number in range(1, competition.rounds + 1)
            for round_pairs in pair_rounds
            for pairing in round_pairs
        ]
    return [
        (round_number, pairing)
        for round_number, round_pairs in enumerate(pair_rounds[:competition.rounds], start=1)
        for pairing in round_pairs
    ]


def _matchup_key(pairing):
    if len(pairing) == 2:
        return tuple(sorted((pairing[0].id, pairing[1].id)))
    side_a = tuple(sorted((pairing[0].id, pairing[2].id)))
    side_b = tuple(sorted((pairing[1].id, pairing[3].id)))
    return tuple(sorted((side_a, side_b)))


def _existing_match_key(match):
    if match.team_a_partner_id or match.team_b_partner_id:
        side_a = tuple(sorted((match.team_a_id, match.team_a_partner_id)))
        side_b = tuple(sorted((match.team_b_id, match.team_b_partner_id)))
        return tuple(sorted((side_a, side_b)))
    return tuple(sorted((match.team_a_id, match.team_b_id)))


def _schedule_slots(competition):
    if competition.match_length_minutes <= 0 or competition.courts <= 0:
        raise ValidationError("Courts and match duration must be greater than zero.")
    slots_per_court = competition.hours_per_day * 60 // competition.match_length_minutes
    if slots_per_court < 1:
        raise ValidationError("Available hours must fit at least one complete match per court.")

    weeks = competition.weeks if competition.kind == Competition.Kind.LEAGUE else 1
    for week_number in range(1, weeks + 1):
        for day_offset in range(competition.available_days):
            day = competition.start_date + timedelta(days=(week_number - 1) * 7 + day_offset)
            for slot_index in range(slots_per_court * competition.courts):
                court_number = slot_index % competition.courts + 1
                time_offset = slot_index // competition.courts
                scheduled_time = datetime.combine(day, competition.start_time) + timedelta(
                    minutes=time_offset * competition.match_length_minutes
                )
                yield (
                    week_number,
                    court_number,
                    timezone.make_aware(scheduled_time, timezone.get_current_timezone()),
                )


def create_schedule(competition):
    """Create missing matchups while preserving every previously scheduled match and score."""
    entrants = list(Registration.objects.filter(competition=competition).order_by("id"))
    expected_matchups = _expected_matchups(competition, entrants)
    existing_matches = list(competition.matches.all())
    existing_counts = {}
    for match in existing_matches:
        key = _existing_match_key(match)
        existing_counts[key] = existing_counts.get(key, 0) + 1

    missing_matchups = []
    for round_number, pairing in expected_matchups:
        key = _matchup_key(pairing)
        if existing_counts.get(key, 0):
            existing_counts[key] -= 1
            continue
        missing_matchups.append((round_number, pairing))

    if not missing_matchups:
        return 0

    slots_per_week = competition.courts * (
        competition.hours_per_day * 60 // competition.match_length_minutes
    ) * competition.available_days
    if competition.kind == Competition.Kind.LEAGUE:
        weekly_limit = min(competition.games_per_week, slots_per_week)
        if weekly_limit <= 0:
            raise ValidationError("Set at least one game per week and provide court availability.")
        existing_by_week = {}
        for match in existing_matches:
            existing_by_week[match.week_number] = existing_by_week.get(match.week_number, 0) + 1
        if len(expected_matchups) > competition.weeks * weekly_limit:
            raise ValidationError(
                f"The current field needs {len(expected_matchups)} matches, but the league settings allow "
                f"{competition.weeks * weekly_limit}. Increase weeks or games per week in Settings."
            )
    else:
        weekly_limit = None
        tournament_capacity = slots_per_week
        if len(expected_matchups) > tournament_capacity:
            raise ValidationError(
                f"The current field needs {len(expected_matchups)} matches, but the courts and time allow "
                f"{tournament_capacity}. Add court time or reduce the rounds."
            )
        existing_by_week = {}

    duration = timedelta(minutes=competition.match_length_minutes)
    occupied_slots = [
        (match.scheduled_at, match.scheduled_at + duration, match.court_number)
        for match in existing_matches
    ]
    occupied_players = [
        (
            match.scheduled_at,
            match.scheduled_at + duration,
            {
                match.team_a_id,
                match.team_b_id,
                match.team_a_partner_id,
                match.team_b_partner_id,
            } - {None},
        )
        for match in existing_matches
    ]
    created = []
    for round_number, pairing in missing_matchups:
        participants = {registration.id for registration in pairing}
        assigned = False
        for week_number, court_number, scheduled_at in _schedule_slots(competition):
            if scheduled_at < timezone.now():
                continue
            if weekly_limit and existing_by_week.get(week_number, 0) >= weekly_limit:
                continue
            slot_end = scheduled_at + duration
            if any(
                court == court_number and start < slot_end and end > scheduled_at
                for start, end, court in occupied_slots
            ):
                continue
            if any(
                players & participants and start < slot_end and end > scheduled_at
                for start, end, players in occupied_players
            ):
                continue

            first, second = pairing[:2]
            partner_a, partner_b = pairing[2:] if len(pairing) == 4 else (None, None)
            created.append(
                Match(
                    competition=competition,
                    round_number=round_number,
                    week_number=round_number if competition.kind == Competition.Kind.TOURNAMENT else week_number,
                    court_number=court_number,
                    scheduled_at=scheduled_at,
                    team_a=first,
                    team_b=second,
                    team_a_partner=partner_a,
                    team_b_partner=partner_b,
                )
            )
            occupied_slots.append((scheduled_at, slot_end, court_number))
            occupied_players.append((scheduled_at, slot_end, participants))
            existing_by_week[week_number] = existing_by_week.get(week_number, 0) + 1
            assigned = True
            break
        if not assigned:
            if competition.kind == Competition.Kind.LEAGUE:
                raise ValidationError(
                    "There isn’t enough future court time for all new matches. Increase weeks, games per week, "
                    "or court availability in Settings, then update the schedule."
                )
            raise ValidationError(
                "There isn’t enough future court time for all new matches. Add court time or adjust the rounds."
            )

    Match.objects.bulk_create(created)
    return len(created)
