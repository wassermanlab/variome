from rest_framework import serializers

from ..models import SV
from .variant_serializer import VariantSerializer


class SVSerializer(serializers.ModelSerializer):
    variant = VariantSerializer(read_only=True)

    class Meta:
        model = SV
        fields = [
            "id",
            "variant",
            "chr",
            "pos",
            "sv_type",
            "end",
            "sv_length",
            "cipos",
            "ciend",
            "imprecise",
            "vcf_ids",
            "mate_ids",
            "event",
            "breakend_alt",
            "mate_chr",
            "mate_pos",
            "orientation",
            "mate_orientation",
            "repeat_unit",
            "reference_repeat_count",
            "alternate_repeat_count",
            "info",
        ]
