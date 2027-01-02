from django.urls import path

from access import customer_google as google
from access import customer_profile as profile
from access import customer_views as views
from checkout import customer_cart, customer_lists, order_access
from checkout import customer_orders as orders
from notifications.views import customer_notifications

app_name = "customer"

urlpatterns = [
    path("", views.account_home, name="home"),
    path("sign-in/", views.sign_in, name="login"),
    path("sign-out/", views.sign_out, name="logout"),
    path("register/", views.signup, name="signup"),
    path("verify/check-email/", views.check_email, name="check-email"),
    path("verify/resend/", views.resend_verification, name="resend"),
    path("password/reset/", views.reset_request, name="reset-request"),
    path("password/reset/<int:pk>/<str:token>/", views.reset_confirm, name="reset-confirm"),
    path("password/change/", views.password_change, name="password-change"),
    path("google/", google.start_sign_in, name="google-start"),
    path("google/link/", google.start_link, name="google-link"),
    path("google/callback/", google.callback, name="google-callback"),
    path("profile/", profile.profile_details, name="profile"),
    path("security/", profile.security, name="security"),
    path("notifications/", customer_notifications, name="notifications"),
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
    path("orders/buy-again/", orders.order_history, {"repeat": True}, name="buy-again-history"),
    path("refund/", profile.refund_help, name="refund"),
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
    path("wishlist/", customer_lists.account_wishlist, name="wishlist"),
    path("wishlist/state/", customer_lists.wishlist_state, name="wishlist-state"),
    path("lists/", customer_lists.lists, name="lists"),
    path("lists/new/", customer_lists.list_name, name="list-create"),
    path("lists/save/<int:product_id>/", customer_lists.save_product, name="save-product"),
    path("lists/<int:pk>/", customer_lists.list_detail, name="list-detail"),
    path("lists/<int:pk>/rename/", customer_lists.list_name, name="list-rename"),
    path("lists/<int:pk>/delete/", customer_lists.list_delete, name="list-delete"),
    path("lists/<int:pk>/cart/", customer_lists.list_to_cart, name="list-to-cart"),
    path(
        "lists/<int:pk>/items/<int:item_id>/edit/",
        customer_lists.edit_list_item,
        name="list-item-edit",
    ),
    path(
        "lists/<int:pk>/items/<int:item_id>/quantity/",
        customer_lists.change_list_quantity,
        name="list-item-quantity",
    ),
    path(
        "lists/<int:pk>/items/<int:item_id>/remove/",
        customer_lists.remove_list_item,
        name="list-item-remove",
    ),
    path(
        "lists/<int:pk>/items/<int:item_id>/cart/",
        customer_lists.list_to_cart,
        name="list-item-to-cart",
    ),
]
