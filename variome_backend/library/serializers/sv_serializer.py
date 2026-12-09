from rest_framework import serializers

from ..models import SV
from .variant_serializer import VariantSerializer


class SVSerializer(serializers.ModelSerializer):
    variant = VariantSerializer(read_only=True)

    class Meta:
        model = SV
        fields = ["id", "variant", "chr", "pos", "sv_type", "info"]
