from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0022_rename_homepage_news_to_announcements"),
    ]

    # Keep the migration recorded by the Admin UI branch's development databases.
    # Apply the combined precision rules after the WINV inventory migrations.
    operations = []
