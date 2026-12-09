import io
import tempfile
from pathlib import Path
from types import SimpleNamespace

from django.contrib import admin
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from variome_backend.library.models import SNV, SV, Variant
from variome_backend.library.serializers import SVSerializer
from variome_backend.library_access.models import UserProfile
from variome_backend.management.VCFCallFilters.SvsCallFilter import SvsCallFilter

from .helpers import ROOT


class SVTests(TestCase):
    def run_import(self, **overrides):
        output, errors = io.StringIO(), io.StringIO()
        options = {
            "vcf_file": str(ROOT / "data" / "fixtures" / "vcf" / "sv-tiny.vcf"),
            "mt_vcf_file": "",
            "out_chr": False,
            "out_hyphens": True,
            "progress": False,
            "severities": False,
            "genes": False,
            "transcripts": False,
            "gvfs": False,
            "annotations": False,
            "consequences": False,
            "vts": False,
            "stdout": output,
            "stderr": errors,
            "verbosity": 1,
        }
        options.update(overrides)
        call_command("import_bvl_vcf", **options)
        self.assertNotIn("FAILED", output.getvalue(), output.getvalue())
        self.assertNotIn("ERRORS", errors.getvalue(), errors.getvalue())

    def test_import_and_api_detail(self):
        for batch in (True, False):
            with self.subTest(batch=batch):
                self.run_import(delete=True, batch=batch)
                SV.objects.filter(variant__variant_id="22-1000-N-DEL").update(
                    info={"END": 1234}
                )
                self.run_import(batch=batch)
                self.assertEqual(SV.objects.count(), 2)
                self.assertEqual(SNV.objects.count(), 1)
                sv = SV.objects.get(variant__variant_id="22-1000-N-DEL")
                self.assertEqual(sv.variant.var_type, "SV")
                self.assertEqual((sv.chr, sv.pos, sv.sv_type), ("22", 1000, "DEL"))
                self.assertEqual(sv.info["END"], 1500)
                self.assertEqual(sv.info["SVLEN"], -500)
                self.assertTrue(admin.site.is_registered(SV))
                self.assertEqual(SVSerializer(sv).data["variant"]["var_type"], "SV")

                user = User.objects.create_user(username=f"sv-user-{batch}")
                UserProfile.objects.update_or_create(
                    user=user, defaults={"accesses_per_day": 100}
                )
                self.client.force_login(user)
                response = self.client.get(reverse("variant", args=[sv.variant_id]))
                self.assertEqual(response.status_code, 200)
                body = response.json()
                self.assertEqual(body["sv"]["info"]["END"], 1500)
                self.assertIsNone(body["snv"])
                self.assertIsNone(body["mt"])
                self.assertFalse(any("SV for variant" in str(e) for e in body["errors"]))
                variant = sv.variant
                variant.delete()
                self.assertFalse(SV.objects.filter(pk=sv.pk).exists())

    def test_missing_detail_and_optional_import(self):
        self.run_import(svs=False)
        self.assertEqual(SV.objects.count(), 0)
        variant = Variant.objects.get(variant_id="22-1000-N-DEL")
        user = User.objects.create_user(username="sv-user")
        UserProfile.objects.update_or_create(
            user=user, defaults={"accesses_per_day": 100}
        )
        self.client.force_login(user)
        body = self.client.get(reverse("variant", args=[variant.id])).json()
        self.assertIsNone(body["sv"])
        self.assertIn(f"SV for variant {variant} not found", body["errors"])

    def test_default_import_with_sv_fixture(self):
        output, errors = io.StringIO(), io.StringIO()
        call_command(
            "import_bvl_vcf",
            vcf_file=str(ROOT / "data" / "fixtures" / "vcf" / "sv-tiny.vcf"),
            mt_vcf_file="",
            progress=False,
            verbosity=1,
            stdout=output,
            stderr=errors,
        )
        self.assertNotIn("FAILED", output.getvalue(), output.getvalue())
        self.assertNotIn("ERRORS", errors.getvalue(), errors.getvalue())
        self.assertEqual(SV.objects.count(), 2)
        self.assertEqual(SNV.objects.count(), 1)

    def test_conflicting_sv_ids_are_rejected(self):
        source = (ROOT / "data" / "fixtures" / "vcf" / "sv-tiny.vcf").read_text()
        duplicate = "22\t1000\t.\tN\t<DEL>\t.\tPASS\tSVTYPE=DEL;END=1600;SVLEN=-600\n"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "conflicting.vcf"
            path.write_text(source + duplicate)
            settings = SimpleNamespace(RANGES=None, OUT_CHR=False, OUT_HYPHENS=True)
            with self.assertRaisesRegex(ValueError, "Conflicting SV records"):
                list(SvsCallFilter(str(path), settings).getTableRows())
