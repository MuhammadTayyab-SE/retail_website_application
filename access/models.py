from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.functions import Lower, Trim
from django.utils import timezone


class Role(models.Model):
    name = models.CharField(max_length=100, unique=True)
    permissions = models.ManyToManyField("auth.Permission", blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class WorkerProfile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    role = models.ForeignKey(Role, on_delete=models.PROTECT, null=True, blank=True)


class CustomerProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="customer_profile"
    )
    email = models.EmailField(unique=True)
    email_verified_at = models.DateTimeField(null=True, blank=True)
    pending_email = models.EmailField(blank=True)
    email_change_id = models.UUIDField(null=True, blank=True)
    phone = models.CharField(max_length=16, blank=True)
    phone_verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "customer"
        verbose_name_plural = "customers"
        default_permissions = ("view",)
        constraints = [
            models.CheckConstraint(
                condition=models.Q(email=Lower(Trim("email"))) & ~models.Q(email=""),
                name="access_customer_email_canonical",
            )
        ]

    def __str__(self):
        return self.user.get_full_name() or f"Customer {self.pk}"

    def update_contact_phone(self, phone):
        return (
            type(self)
            .objects.filter(pk=self.pk)
            .exclude(phone=phone)
            .update(phone=phone, phone_verified_at=None)
        )

    def clean(self):
        super().clean()
        self.email = self.email.strip().lower()
        if self.user_id and (
            self.user.is_staff
            or self.user.is_superuser
            or WorkerProfile.objects.filter(user_id=self.user_id).exists()
        ):
            raise ValidationError({"user": "Select a customer user without staff access."})


class CustomerAddress(models.Model):
    customer = models.ForeignKey(
        CustomerProfile, on_delete=models.CASCADE, related_name="addresses"
    )
    label = models.CharField(max_length=50)
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    phone = models.CharField(max_length=16, blank=True)
    alternate_phone = models.CharField(max_length=16, blank=True)
    address = models.CharField(max_length=300)
    landmark = models.CharField(max_length=200, blank=True)
    city = models.CharField(max_length=100)
    postal_code = models.CharField(max_length=20, blank=True)
    notes = models.CharField(max_length=2000, blank=True)
    is_default = models.BooleanField(default=False)

    class Meta:
        default_permissions = ()
        ordering = ("-is_default", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("customer",),
                condition=models.Q(is_default=True),
                name="access_one_default_customer_address",
            ),
        ]


class CustomerAuthSettings(models.Model):
    class PhoneChannel(models.TextChoices):
        SMS = "sms", "SMS"
        WHATSAPP = "whatsapp", "WhatsApp"

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    registration_enabled = models.BooleanField(default=False)
    google_enabled = models.BooleanField(default=False)
    default_phone_country = models.CharField(max_length=2, default="PK")
    sms_enabled = models.BooleanField(default=False)
    whatsapp_enabled = models.BooleanField(default=False)
    preferred_phone_channel = models.CharField(
        max_length=8, choices=PhoneChannel, default=PhoneChannel.SMS
    )
    phone_code_expiry = models.PositiveSmallIntegerField(
        default=300, validators=[MinValueValidator(60), MaxValueValidator(600)]
    )
    phone_resend_delay = models.PositiveSmallIntegerField(
        default=60, validators=[MinValueValidator(30), MaxValueValidator(180)]
    )
    phone_max_attempts = models.PositiveSmallIntegerField(
        default=5, validators=[MinValueValidator(3), MaxValueValidator(8)]
    )
    phone_hourly_limit = models.PositiveSmallIntegerField(
        default=5, validators=[MinValueValidator(2), MaxValueValidator(10)]
    )

    class Meta:
        verbose_name = "customer authentication settings"
        verbose_name_plural = "customer authentication settings"
        default_permissions = ("view", "change")
        constraints = [
            models.CheckConstraint(condition=models.Q(id=1), name="access_single_auth_settings")
        ]

    def __str__(self):
        return "Customer authentication"

    @classmethod
    def registration_is_enabled(cls):
        return cls.objects.filter(pk=1, registration_enabled=True).exists()


class CustomerAuthThrottle(models.Model):
    key = models.CharField(max_length=64, primary_key=True, editable=False)
    expires_at = models.DateTimeField(db_index=True)
    attempts = models.PositiveIntegerField(default=0)

    class Meta:
        default_permissions = ()


class CustomerGoogleIdentity(models.Model):
    customer = models.OneToOneField(
        CustomerProfile, on_delete=models.CASCADE, related_name="google_identity"
    )
    subject = models.CharField(max_length=255, unique=True)

    class Meta:
        default_permissions = ()


class CheckoutPhoneChallenge(models.Model):
    scope_key = models.CharField(max_length=64, primary_key=True, editable=False)
    phone_key = models.CharField(max_length=64)
    verifier = models.CharField(max_length=64)
    generation = models.UUIDField()
    expires_at = models.DateTimeField(db_index=True)
    resend_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    verified_at = models.DateTimeField(null=True, blank=True)
    delivered = models.BooleanField(default=False)

    class Meta:
        default_permissions = ()


class CustomerEmailCode(models.Model):
    customer = models.OneToOneField(
        CustomerProfile, on_delete=models.CASCADE, primary_key=True, related_name="email_code"
    )
    verifier = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)

    class Meta:
        default_permissions = ()


class CustomerEmailRequest(models.Model):
    class Purpose(models.TextChoices):
        EMAIL_CHANGE = "change", "Verify new address"
        EMAIL_CHANGED = "changed", "Notify previous address"

    customer = models.ForeignKey(CustomerProfile, on_delete=models.CASCADE)
    email_key = models.CharField(max_length=64)
    verify = models.BooleanField()
    available_at = models.DateTimeField(default=timezone.now, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    purpose = models.CharField(max_length=7, choices=Purpose, blank=True)
    recipient = models.EmailField(blank=True)
    change_id = models.UUIDField(null=True, blank=True)

    class Meta:
        ordering = ["available_at", "pk"]
        default_permissions = ()


class AttributedModel(models.Model):
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        editable=False,
        on_delete=models.PROTECT,
        related_name="%(app_label)s_%(class)s_created",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        editable=False,
        on_delete=models.PROTECT,
        related_name="%(app_label)s_%(class)s_updated",
    )
    created_at = models.DateTimeField(null=True, blank=True, editable=False)
    updated_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        from access.audit import current_request

        request = current_request.get()
        actor = request.user if request and request.user.is_authenticated else None
        now = timezone.now()
        if self._state.adding:
            self.created_at = now
            if request:
                self.created_by = actor
        elif actor:
            # Keep original attribution even if a caller supplies replacement values.
            original = type(self).objects.only("created_at", "created_by").get(pk=self.pk)
            self.created_at, self.created_by_id = original.created_at, original.created_by_id
        self.updated_at = now
        self.updated_by = actor
        if kwargs.get("update_fields") is not None:
            if not kwargs["update_fields"]:
                return
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"updated_at", "updated_by"}
        return super().save(*args, **kwargs)


class ImmutableLogQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise PermissionDenied("Audit history cannot be changed.")

    def delete(self):
        raise PermissionDenied("Audit history cannot be deleted.")


class AuditEvent(models.Model):
    # Snapshot identifiers deliberately survive deletion of users and business records.
    actor_id = models.PositiveBigIntegerField(null=True, blank=True, db_index=True)
    actor_name = models.CharField(max_length=150, blank=True)
    occurred_at = models.DateTimeField(auto_now_add=True, db_index=True)
    action = models.CharField(max_length=40, db_index=True)
    module = models.CharField(max_length=100, db_index=True)
    target_id = models.CharField(max_length=100, blank=True)
    outcome = models.CharField(max_length=20, default="success", db_index=True)
    details = models.JSONField(default=dict, blank=True)
    objects = ImmutableLogQuerySet.as_manager()

    class Meta:
        ordering = ["-occurred_at", "-pk"]

    def save(self, *args, **kwargs):
        if not self._state.adding or (self.pk and type(self).objects.filter(pk=self.pk).exists()):
            raise PermissionDenied("Audit history cannot be changed.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionDenied("Audit history cannot be deleted.")

    def __str__(self):
        return f"{self.actor_name or 'Anonymous'}: {self.action} ({self.outcome})"

    @property
    def action_label(self):
        return self.action.replace("_", " ").title()

    @property
    def module_label(self):
        return {
            "catalog.category": "Categories",
            "catalog.brand": "Brands",
            "catalog.product": "Products",
            "catalog.productvariant": "Product variants",
            "catalog.productphoto": "Product photos",
            "auth.user": "Workers",
            "access.role": "Roles",
            "access.workerprofile": "Worker roles",
            "access.auditevent": "Activity log",
            "checkout.order": "Orders",
            "checkout.deliverypolicy": "Order settings",
            "checkout.coupon": "Coupons",
            "authentication": "Authentication",
            "portal": "Dashboard",
        }.get(self.module, self.module)

    @property
    def actor_display(self):
        return self.details.get("actor_display") or self.actor_name or "Anonymous user"

    @property
    def target_label(self):
        return self.details.get("target_name") or (
            f"Record #{self.target_id}" if self.target_id else ""
        )

    @property
    def target_type(self):
        return self.details.get("target_type") or {
            "catalog.category": "Category",
            "catalog.brand": "Brand",
            "catalog.product": "Product",
            "catalog.productvariant": "Product variant",
            "catalog.productphoto": "Product photo",
            "auth.user": "Worker",
            "access.role": "Role",
            "access.workerprofile": "Worker role",
            "access.auditevent": "Activity entry",
            "checkout.order": "Order",
            "checkout.deliverypolicy": "Order settings",
            "checkout.coupon": "Coupon",
            "portal": "Dashboard",
        }.get(self.module, self.module_label)

    @property
    def activity_title(self):
        if self.module == "authentication":
            return {
                "login": "Signed in" if self.outcome == "success" else "Sign-in failed",
                "logout": "Signed out",
            }.get(self.action, self.action_label)
        sale = self.details.get("changes", {}).get("Active On Sale", {})
        if (
            self.module in {"catalog.product", "catalog.productvariant"}
            and sale.get("after") == "Yes"
        ):
            return f"Started sale for {self.target_type}"
        if (
            self.module in {"catalog.product", "catalog.productvariant"}
            and sale.get("after") == "No"
        ):
            return f"Ended sale for {self.target_type}"
        active = self.details.get("changes", {}).get("Is Active", {})
        if self.action == "update" and active.get("after") == "Yes":
            return f"Activated {self.target_type}"
        if self.action == "update" and active.get("after") == "No":
            return f"Deactivated {self.target_type}"
        if self.module == "catalog.productphoto" and self.action == "create":
            return "Added Product photo"
        if self.module == "catalog.productphoto" and self.action == "delete":
            return "Removed Product photo"
        verbs = {
            "create": "Created",
            "update": "Updated",
            "delete": "Deleted",
            "view": "Viewed",
            "request": "Submitted changes to",
            "permissions_change": "Changed permissions for",
            "password_change": "Changed password for",
            "password_reset": "Reset password for",
            "stock_received": "Added stock to",
        }
        return f"{verbs.get(self.action, self.action_label)} {self.target_type}".strip()

    @property
    def activity_summary(self):
        if self.module == "authentication":
            return "Account authentication"
        if self.target_label:
            return self.target_label
        route = self.details.get("route")
        return route.replace("_", " ").title() if route else self.module_label

    @property
    def change_items(self):
        changes = self.details.get("changes", {})
        return [
            {"field": field, "before": values.get("before"), "after": values.get("after")}
            for field, values in changes.items()
        ]

    @property
    def history_module(self):
        return self.details.get("subject_module") or self.module

    @property
    def history_id(self):
        return self.details.get("subject_id") or self.target_id

    @property
    def has_record_history(self):
        return bool(self.history_id and self.history_module.startswith(("catalog.", "access.")))
