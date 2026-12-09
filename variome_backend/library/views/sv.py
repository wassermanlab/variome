from ..models import SV
from ..serializers import SVSerializer


def sv_detail(variant):
    return SVSerializer(SV.objects.get(variant=variant)).data
