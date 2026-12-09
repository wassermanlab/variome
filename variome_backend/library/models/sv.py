from django.db import models

from .variant import Variant


class SV(models.Model):
    variant = models.OneToOneField(
        Variant, on_delete=models.CASCADE, db_column="variant", related_name="sv"
    )
    chr = models.CharField(max_length=30)
    pos = models.PositiveIntegerField()
    sv_type = models.CharField(max_length=30)
    info = models.JSONField(default=dict)
    # Additional fields can be promoted from INFO as the SV schema is defined.

    class Meta:
        verbose_name_plural = "Structural variants"

    def __str__(self):
        return self.variant.variant_id
