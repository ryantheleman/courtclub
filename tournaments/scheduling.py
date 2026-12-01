from datetime import datetime, timedelta

from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import Competition, Match, Registration


def scramble_round_robin(entrants, rounds):
    """Rotate partners each round and assign each four-player group to one match."""
    players = list(entrants)
    if len(players) < 4 or len(players) % 4:
        raise ValidationError("Scramble needs at least four players, in groups of four.")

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


def create_schedule(competition):
    if competition.matches.exists():
        raise ValidationError("A schedule already exists. Ask the organizer to update individual matches instead.")

    entrants = list(Registration.objects.filter(competition=competition).order_by("id"))
    if len(entrants) < 2:
        raise ValidationError("At least two registered teams are needed to build a schedule.")

    if competition.division == Competition.Division.SCRAMBLE:
        pair_rounds = scramble_round_robin(entrants, competition.rounds)
    else:
        pair_rounds = round_robin(entrants)
    if competition.kind == Competition.Kind.LEAGUE:
        if not pair_rounds:
            raise ValidationError("Set at least one league round before building the schedule.")
        if competition.division == Competition.Division.SCRAMBLE:
            all_pairs = [pair for round_pairs in pair_rounds for pair in round_pairs]
        else:
            all_pairs = [
                pair
                for _ in range(competition.rounds)
                for round_pairs in pair_rounds
                for pair in round_pairs
            ]
        if len(all_pairs) > competition.weeks * competition.games_per_week:
            raise ValidationError(
                f"The selected rounds need {len(all_pairs)} matches, but "
                f"{competition.weeks} weeks at {competition.games_per_week} games per week "
                f"allow {competition.weeks * competition.games_per_week}. Add weeks or games per week."
            )
        week_rounds = []
        for offset in range(0, len(all_pairs), competition.games_per_week):
            week_number = offset // competition.games_per_week + 1
            week_rounds.append((week_number, all_pairs[offset:offset + competition.games_per_week]))
    else:
        if competition.division != Competition.Division.SCRAMBLE:
            pair_rounds = pair_rounds[: competition.rounds]
        all_pairs = [pair for round_pairs in pair_rounds for pair in round_pairs]
        week_rounds = [(round_number + 1, pairs) for round_number, pairs in enumerate(pair_rounds)]

    slots_per_day = competition.courts * (competition.hours_per_day * 60 // competition.match_length_minutes)
    if slots_per_day < 1:
        raise ValidationError("Available hours must fit at least one complete match per court.")

    scheduled = []
    total_matches = sum(len(pairs) for _, pairs in week_rounds)
    if competition.kind == Competition.Kind.TOURNAMENT and total_matches > slots_per_day * competition.available_days:
        raise ValidationError(
            f"This field needs {total_matches} match slots, but your courts and time allow "
            f"{slots_per_day * competition.available_days}. Add court time or reduce the rounds."
        )
    if competition.kind == Competition.Kind.LEAGUE and competition.games_per_week > slots_per_day * competition.available_days:
        raise ValidationError(
            f"Your courts and available hours fit {slots_per_day * competition.available_days} "
            "games per week. Reduce games per week or add court time."
        )

    running_slot_index = 0
    for week_or_day, pairs in week_rounds:
        for match_index, pairing in enumerate(pairs):
            first, second = pairing[:2]
            partner_a, partner_b = pairing[2:] if len(pairing) == 4 else (None, None)
            if competition.kind == Competition.Kind.LEAGUE:
                day_offset, slot_index = divmod(match_index, slots_per_day)
                day = competition.start_date + timedelta(days=(week_or_day - 1) * 7 + day_offset)
            else:
                day_offset, slot_index = divmod(running_slot_index, slots_per_day)
                day = competition.start_date + timedelta(days=day_offset)
                running_slot_index += 1
            if day_offset >= competition.available_days:
                raise ValidationError(
                    f"Week {week_or_day} needs more court days than are available. "
                    "Add days or reduce games per week."
                )

            court = slot_index % competition.courts + 1
            time_offset = slot_index // competition.courts
            scheduled_time = datetime.combine(day, competition.start_time) + timedelta(
                minutes=time_offset * competition.match_length_minutes
            )
            scheduled_at = timezone.make_aware(scheduled_time, timezone.get_current_timezone())
            scheduled.append(
                Match(
                    competition=competition,
                    round_number=week_or_day,
                    week_number=week_or_day,
                    court_number=court,
                    scheduled_at=scheduled_at,
                    team_a=first,
                    team_b=second,
                    team_a_partner=partner_a,
                    team_b_partner=partner_b,
                )
            )

    Match.objects.bulk_create(scheduled)
    return len(scheduled)
