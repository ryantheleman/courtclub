# Court Club

A Django pickleball league and tournament app for creating divisions, registering teams, generating court schedules, reporting scores, and following live standings.

**GitHub repository:** [ryantheleman/courtclub](https://github.com/ryantheleman/courtclub)

## Run locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) for a home page with a quick local-game search and links to your leagues. Use **Discover** to filter public competitions by location and type, view upcoming matches, or open external pickleball searches. **My leagues** separates competitions you’ve joined from those you manage. Share a private league’s invite link or six-character code so invited players can access it. Organizers can generate and adjust schedules, add matches, edit match teams, rounds, courts, times, and notes, update settings and rosters, and correct scores. Players can enter scores for their own matches.

## Deploy to Render

1. Push this project to a GitHub repository.
2. In Render, choose **New → Blueprint**, connect the repository, and apply the `render.yaml` blueprint.
3. Wait for the web service and PostgreSQL database to finish deploying. Render runs migrations during the build.
4. Open the service URL and create your organizer account.

The blueprint provisions PostgreSQL so registrations, matches, scores, and resized player profile photos persist across deploys. The default local setup uses SQLite. Render assigns the public website URL after the Blueprint has been applied.

## What’s included

- Password-protected player accounts and organizer-owned competitions.
- Private account settings for name, email, optional phone and location, pickleball preferences, profile photo, and password changes.
- Public competition discovery by city/state, with upcoming public matches and live web-search links for other pickleball opportunities. Private competitions remain visible only to organizers, registered players, and people with the invite code.
- Separate Home, Discover, and My leagues pages, with mobile-friendly navigation and compact discovery filters.
- Women’s doubles, men’s doubles, mixed doubles, and scramble divisions at beginner, intermediate, or advanced skill levels.
- League and tournament setup with player limits, court count, availability, match duration, rounds, weeks, and games per week.
- Private join codes, player registration, and read-only spectator links.
- Round-robin scheduling, court assignment, and organizer tools to create or edit match teams, rounds, courts, times, and notes with court/player conflict checks. Organizers can add signed-up accounts after the initial schedule; missing matchups are added without replacing played games or scores. If the configured season has no capacity left, increase its weeks or games per week and update the schedule.
- Player/organizer score entry and live wins/losses and total-points leaderboards.
