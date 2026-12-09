from pathlib import Path

from django.conf import settings
from django.core.management import call_command

from .import_bvl_vcf import Command as VCFImportCommand


class Command(VCFImportCommand):
    help = "Import development fixtures using import_bvl_vcf"

    def add_arguments(self, parser):
        super().add_arguments(parser)
        fixtures = Path(settings.BASE_DIR) / "data" / "fixtures"
        parser.set_defaults(
            vcf_file=str(fixtures / "vcf" / "nuclear-tiny.vcf"),
            mt_vcf_file=str(fixtures / "vcf" / "mt.vcf"),
            sv_vcf_file=str(fixtures / "vcf" / "sv-tiny.vcf")
        )

    def handle(self, **options):
        options["stdout"] = self.stdout
        options["stderr"] = self.stderr
        return call_command("import_bvl_vcf", **options)
