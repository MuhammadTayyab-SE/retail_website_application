from django.urls import path

from access import customer_google as google
from access import customer_profile as profile
from access import customer_views as views
from checkout import customer_cart, order_access
from checkout import customer_orders as orders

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
    path("profile/", profile.profile_details, name="profile"),
    path("security/", profile.security, name="security"),
    path("security/email/", profile.email_change, name="email-change"),
    path(
        "security/email/confirm/<str:token>/",
        profile.email_change_confirm,
        name="email-change-confirm",
    ),
    path("profile/phone/", profile.phone_change, name="phone-change"),
    path("addresses/", profile.addresses, name="addresses"),
    path("addresses/new/", profile.address_form, name="address-add"),
    path("addresses/<int:pk>/", profile.address_form, name="address-edit"),
    path("addresses/<int:pk>/default/", profile.address_default, name="address-default"),
    path("addresses/<int:pk>/remove/", profile.address_delete, name="address-delete"),
    path("orders/", orders.order_history, name="orders"),
    path("orders/claim/", order_access.claim_order, name="claim-order"),
    path("orders/<uuid:public_id>/", orders.order_detail, name="order-detail"),
    path("orders/<uuid:public_id>/cancel/", orders.order_cancel, name="order-cancel"),
    path("orders/<uuid:public_id>/buy-again/", customer_cart.buy_again, name="buy-again"),
    path(
        "orders/<uuid:public_id>/buy-again/<int:item_id>/",
        customer_cart.buy_again,
        name="buy-item-again",
    ),
    path("cart/", customer_cart.owned_cart, name="cart"),
]
