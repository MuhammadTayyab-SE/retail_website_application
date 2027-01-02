from django import template

from config.admin_menu import admin_menu

register = template.Library()

# The menu needs the finished page context: it marks Parent Categories from values that the
# category views add after the admin site has built its own.
register.simple_tag(admin_menu, takes_context=True, name="admin_menu")
