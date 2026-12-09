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
                    info={"END": 1234},
                    end=1234,
                    sv_length=10,
                    cipos=None,
                    ciend=[0, 0],
                    imprecise=False,
                )
                SV.objects.filter(variant__variant_id="22-21000-N-CNV").update(
                    end=1, sv_length=1, cipos=[0, 0], ciend=[0, 0], imprecise=True
                )
                SV.objects.filter(variant__variant_id="22-22000-N-STR").update(
                    repeat_unit="A", reference_repeat_count=1, alternate_repeat_count=2
                )
                SV.objects.filter(chr="8", pos=10000, sv_type="BND").update(
                    mate_chr="1", mate_pos=1, mate_ids=None, event=None
                )
                self.run_import(batch=batch)
                self.assertEqual(SV.objects.count(), 26)
                self.assertEqual(SNV.objects.count(), 1)
                sv = SV.objects.get(variant__variant_id="22-1000-N-DEL")
                self.assertEqual(sv.variant.var_type, "SV")
                self.assertEqual((sv.chr, sv.pos, sv.sv_type), ("22", 1000, "DEL"))
                self.assertEqual(sv.info["END"], 1500)
                self.assertEqual(sv.info["SVLEN"], -500)
                self.assertEqual(
                    (sv.end, sv.sv_length, sv.cipos, sv.ciend, sv.imprecise),
                    (1500, -500, [-5, 5], [-10, 10], True),
                )
                missing = SV.objects.get(variant__variant_id="22-21000-N-CNV")
                self.assertEqual(
                    (
                        missing.end,
                        missing.sv_length,
                        missing.cipos,
                        missing.ciend,
                        missing.imprecise,
                    ),
                    (None, None, None, None, None),
                )
                self.assertEqual(
                    set(SV.objects.values_list("sv_type", flat=True)),
                    {"DEL", "DUP", "INV", "INS", "CNV", "STR", "BND", "TRA"},
                )
                repeat = SV.objects.get(variant__variant_id="22-22000-N-STR")
                self.assertEqual(
                    (
                        repeat.repeat_unit,
                        repeat.reference_repeat_count,
                        repeat.alternate_repeat_count,
                    ),
                    ("CAG", 12, 24),
                )
                unknown_repeat = SV.objects.get(variant__variant_id="22-24000-N-STR")
                self.assertIsNone(unknown_repeat.reference_repeat_count)
                self.assertIsNone(unknown_repeat.alternate_repeat_count)
                breakend = SV.objects.get(chr="8", pos=10000, sv_type="BND")
                mate = SV.objects.get(chr="22", pos=25000, sv_type="BND")
                self.assertEqual(
                    (
                        breakend.vcf_ids,
                        breakend.mate_ids,
                        breakend.event,
                        breakend.breakend_alt,
                        breakend.mate_chr,
                        breakend.mate_pos,
                        breakend.orientation,
                        breakend.mate_orientation,
                    ),
                    (
                        ["bnd1"],
                        ["bnd2"],
                        "translocation1",
                        "N]22:25000]",
                        "22",
                        25000,
                        "-",
                        "-",
                    ),
                )
                self.assertEqual(
                    (
                        mate.sv_type,
                        mate.vcf_ids,
                        mate.mate_ids,
                        mate.mate_chr,
                        mate.mate_pos,
                    ),
                    ("BND", ["bnd2"], ["bnd1"], "8", 10000),
                )
                symbolic_tra = SV.objects.get(variant__variant_id="22-26000-N-TRA")
                self.assertEqual(
                    (symbolic_tra.mate_chr, symbolic_tra.mate_pos), ("8", 30000)
                )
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
                self.assertEqual(
                    {
                        key: body["sv"][key]
                        for key in ("end", "sv_length", "cipos", "ciend", "imprecise")
                    },
                    {
                        "end": 1500,
                        "sv_length": -500,
                        "cipos": [-5, 5],
                        "ciend": [-10, 10],
                        "imprecise": True,
                    },
                )
                missing_body = self.client.get(
                    reverse("variant", args=[missing.variant_id])
                ).json()
                self.assertIsNone(missing_body["sv"]["end"])
                self.assertIsNone(missing_body["sv"]["imprecise"])
                repeat_body = self.client.get(
                    reverse("variant", args=[repeat.variant_id])
                ).json()
                self.assertEqual(repeat_body["sv"]["repeat_unit"], "CAG")
                self.assertEqual(repeat_body["sv"]["alternate_repeat_count"], 24)
                breakend_body = self.client.get(
                    reverse("variant", args=[breakend.variant_id])
                ).json()
                self.assertEqual(breakend_body["sv"]["mate_ids"], ["bnd2"])
                self.assertEqual(breakend_body["sv"]["mate_pos"], 25000)
                self.assertEqual(breakend_body["sv"]["breakend_alt"], "N]22:25000]")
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
        self.assertEqual(SV.objects.count(), 26)
        self.assertEqual(SNV.objects.count(), 1)

    def test_list_and_missing_sv_length(self):
        source = (ROOT / "data" / "fixtures" / "vcf" / "sv-tiny.vcf").read_text()
        source = source.replace("ID=SVLEN,Number=1", "ID=SVLEN,Number=.")
        source = source.replace("SVLEN=-500;CIPOS", "SVLEN=-500,-501;CIPOS")
        source = source.replace("SVLEN=75", "SVLEN=.", 1)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "lengths.vcf"
            path.write_text(source)
            settings = SimpleNamespace(RANGES=None, OUT_CHR=False, OUT_HYPHENS=True)
            rows = {
                row["pos"]: row
                for row in SvsCallFilter(str(path), settings).getTableRows()
            }
        self.assertEqual(rows[1000]["sv_length"], -500)
        self.assertIsNone(rows[5000]["sv_length"])

    def test_import_from_sv_file(self):
        self.run_import(
            vcf_file="",
            sv_vcf_file=str(ROOT / "data" / "fixtures" / "vcf" / "sv-tiny.vcf"),
        )
        self.assertEqual(SV.objects.count(), 26)
        self.assertFalse(SNV.objects.exists())
        insertion = SV.objects.get(variant__variant_id="22-5000-N-INS")
        self.assertEqual((insertion.sv_length, insertion.end), (75, None))

    def test_breakend_orientations_have_distinct_ids(self):
        source = (ROOT / "data" / "fixtures" / "vcf" / "sv-tiny.vcf").read_text()
        long_alt = "N" * 500 + "]8:11111]"
        for alt in ("N[8:11111[", "N]8:11111]", "[8:11111[N", "]8:11111]N", long_alt):
            source += f"22\t27000\t.\tN\t{alt}\t.\tPASS\tSVTYPE=BND\n"
        source += "22\t28000\t.\tN\tN.\t.\tPASS\t.\n"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "orientations.vcf"
            path.write_text(source)
            self.run_import(vcf_file=str(path))
            self.run_import(vcf_file=str(path))
        breakends = SV.objects.filter(chr="22", pos=27000)
        self.assertEqual(breakends.count(), 5)
        long_breakend = breakends.get(breakend_alt=long_alt)
        self.assertRegex(
            long_breakend.variant.variant_id, r"^22-27000-N-BND[0-9a-f]{16}$"
        )
        self.assertLessEqual(
            len(long_breakend.variant.variant_id),
            Variant._meta.get_field("variant_id").max_length,
        )
        self.assertEqual(
            set(breakends.values_list("orientation", "mate_orientation")),
            {("+", "+"), ("+", "-"), ("-", "+"), ("-", "-")},
        )
        single = SV.objects.get(chr="22", pos=28000)
        self.assertEqual((single.sv_type, single.breakend_alt), ("BND", "N."))
        self.assertIsNone(single.mate_chr)
        self.assertIsNone(single.mate_pos)
        self.assertIsNone(single.mate_orientation)

    def test_conflicting_sv_ids_are_rejected(self):
        source = (ROOT / "data" / "fixtures" / "vcf" / "sv-tiny.vcf").read_text()
        duplicate = "22\t1000\t.\tN\t<DEL>\t.\tPASS\tSVTYPE=DEL;END=1600;SVLEN=-600\n"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "conflicting.vcf"
            path.write_text(source + duplicate)
            settings = SimpleNamespace(RANGES=None, OUT_CHR=False, OUT_HYPHENS=True)
            with self.assertRaisesRegex(ValueError, "Conflicting SV records"):
                list(SvsCallFilter(str(path), settings).getTableRows())
