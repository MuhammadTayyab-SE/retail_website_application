from django.urls import path

from access import customer_google as google
from access import customer_views as views

app_name = "customer"

urlpatterns = [
    path("", views.account_home, name="home"),
    path("sign-in/", views.sign_in, name="login"),
    path("sign-out/", views.sign_out, name="logout"),
    path("register/", views.signup, name="signup"),
    path("verify/<int:pk>/<str:token>/", views.verify, name="verify"),
    path("verify/resend/", views.resend_verification, name="resend"),
    path("password/reset/", views.reset_request, name="reset-request"),
    path("password/reset/<int:pk>/<str:token>/", views.reset_confirm, name="reset-confirm"),
    path("password/change/", views.password_change, name="password-change"),
    path("google/", google.start_sign_in, name="google-start"),
    path("google/link/", google.start_link, name="google-link"),
    path("google/callback/", google.callback, name="google-callback"),
]
