from django.contrib import admin

from .models import Competition, Match, Registration


class RegistrationInline(admin.TabularInline):
    model = Registration
    extra = 0


class MatchInline(admin.TabularInline):
    model = Match
    extra = 0
    fk_name = "team_a"


@admin.register(Competition)
class CompetitionAdmin(admin.ModelAdmin):
    list_display = ("name", "owner", "kind", "division", "start_date", "join_code")
    list_filter = ("kind", "division", "skill_level", "signup_open")
    search_fields = ("name", "venue", "join_code")
    inlines = [RegistrationInline]


@admin.register(Match)
class MatchAdmin(admin.ModelAdmin):
    list_display = ("competition", "round_number", "scheduled_at", "court_number", "team_a", "team_b", "score_a", "score_b")
    list_filter = ("competition", "completed")


admin.site.register(Registration)
