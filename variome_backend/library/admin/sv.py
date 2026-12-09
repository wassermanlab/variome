from django.contrib import admin

from ..models import SV


class SVAdmin(admin.ModelAdmin):
    list_display = ("id", "variant", "chr", "pos", "sv_type")
    list_display_links = ("id", "variant")
    autocomplete_fields = ("variant",)
    list_filter = ("sv_type",)


admin.site.register(SV, SVAdmin)
