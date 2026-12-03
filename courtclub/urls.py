from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path, reverse_lazy

from tournaments import views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/login/", auth_views.LoginView.as_view(template_name="registration/login.html"), name="login"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("accounts/signup/", views.signup, name="signup"),
    path("accounts/password/change/", auth_views.PasswordChangeView.as_view(
        template_name="registration/password_change_form.html",
        success_url=reverse_lazy("profile_settings"),
    ), name="password_change"),
    path("account/", views.profile_settings, name="profile_settings"),
    path("account/photo/", views.profile_photo, name="profile_photo"),
    path("", views.dashboard, name="dashboard"),
    path("discover/", views.discover, name="discover"),
    path("leagues/", views.my_leagues, name="my_leagues"),
    path("join/", views.join_by_code, name="join_by_code"),
    path("competitions/new/", views.competition_create, name="competition_create"),
    path("competitions/<uuid:competition_id>/", views.competition_detail, name="competition_detail"),
    path("competitions/<uuid:competition_id>/edit/", views.competition_edit, name="competition_edit"),
    path("competitions/<uuid:competition_id>/register/", views.registration_create, name="registration_create"),
    path("competitions/<uuid:competition_id>/teams/add/", views.registration_add, name="registration_add"),
    path(
        "competitions/<uuid:competition_id>/teams/<int:registration_id>/edit/",
        views.registration_update,
        name="registration_update",
    ),
    path("competitions/<uuid:competition_id>/schedule/", views.schedule_generate, name="schedule_generate"),
    path(
        "competitions/<uuid:competition_id>/matches/new/",
        views.match_create,
        name="match_create",
    ),
    path(
        "competitions/<uuid:competition_id>/matches/<int:match_id>/edit/",
        views.match_edit,
        name="match_edit",
    ),
    path(
        "competitions/<uuid:competition_id>/matches/<int:match_id>/score/",
        views.match_score,
        name="match_score",
    ),
    path(
        "competitions/<uuid:competition_id>/matches/<int:match_id>/schedule/",
        views.match_edit,
        name="match_schedule",
    ),
    path("join/<str:join_code>/", views.join_competition, name="join_competition"),
]
