# Court Club

A Django pickleball league and tournament app for creating divisions, registering teams, generating court schedules, reporting scores, and following live standings.

## Run locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000), create an account, and create a competition. Share its invite link or six-character code so players can register and spectators can follow scores. The organizer can generate and adjust the schedule, update competition settings and rosters, and correct scores. Players can enter scores for their own matches.

## Deploy to Render

1. Push this project to a GitHub repository.
2. In Render, choose **New → Blueprint**, connect the repository, and apply the `render.yaml` blueprint.
3. Wait for the web service and PostgreSQL database to finish deploying. Render runs migrations during the build.
4. Open the service URL and create your organizer account.

The blueprint provisions PostgreSQL so registrations, matches, and scores persist across deploys. The default local setup uses SQLite.

## What’s included

- Password-protected player accounts and organizer-owned competitions.
- Women’s doubles, men’s doubles, mixed doubles, and scramble divisions at beginner, intermediate, or advanced skill levels.
- League and tournament setup with player limits, court count, availability, match duration, rounds, weeks, and games per week.
- Private join codes, player registration, and read-only spectator links.
- Round-robin scheduling, court assignment, editable match times, and court-conflict checks.
- Player/organizer score entry and live wins/losses and total-points leaderboards.
