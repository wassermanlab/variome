from django.db import models

from .variant import Variant


class SV(models.Model):
    variant = models.OneToOneField(
        Variant, on_delete=models.CASCADE, db_column="variant", related_name="sv"
    )
    chr = models.CharField(max_length=30)
    pos = models.PositiveIntegerField()
    sv_type = models.CharField(max_length=30)
    end = models.PositiveIntegerField(null=True, blank=True)
    sv_length = models.IntegerField(null=True, blank=True)
    cipos = models.JSONField(null=True, blank=True)
    ciend = models.JSONField(null=True, blank=True)
    imprecise = models.BooleanField(null=True, blank=True)
    vcf_ids = models.JSONField(null=True, blank=True)
    mate_ids = models.JSONField(null=True, blank=True)
    event = models.CharField(max_length=255, null=True, blank=True)
    breakend_alt = models.TextField(null=True, blank=True)
    mate_chr = models.CharField(max_length=255, null=True, blank=True)
    mate_pos = models.PositiveIntegerField(null=True, blank=True)
    orientation = models.CharField(max_length=1, null=True, blank=True)
    mate_orientation = models.CharField(max_length=1, null=True, blank=True)
    repeat_unit = models.TextField(null=True, blank=True)
    reference_repeat_count = models.PositiveIntegerField(null=True, blank=True)
    alternate_repeat_count = models.PositiveIntegerField(null=True, blank=True)
    info = models.JSONField(default=dict)
    # Additional fields can be promoted from INFO as the SV schema is defined.

    class Meta:
        verbose_name_plural = "Structural variants"

    def __str__(self):
        return self.variant.variant_id
