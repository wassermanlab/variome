from itertools import chain

import vcfpy

from variome_backend.management.VCFCallFilters.CallFilter import CallFilter


class SvsCallFilter(CallFilter):
    """Generate structural-variant table rows from the nuclear VCF."""

    def getTableRows(self):
        seen = {}
        for record in chain(
            self.vcf_record_stream(self._vcf_file_path), self.sv_record_stream()
        ):
            if self.is_mitochondrial(record) or not self.is_structural_variant(record):
                continue
            variant = self.make_variant_id(record)
            chromosome, position = self.get_record_coordinates(record)
            sv_length = record.INFO.get("SVLEN")
            if isinstance(sv_length, list):
                sv_length = sv_length[0] if sv_length else None
            allele = record.ALT[0]
            mate_ids = record.INFO.get("MATEID")
            if isinstance(mate_ids, str):
                mate_ids = [mate_ids]
            if isinstance(allele, vcfpy.BreakEnd):
                mate_chr = allele.mate_chrom
                mate_pos = allele.mate_pos
                orientation = allele.orientation
                mate_orientation = allele.mate_orientation
            else:
                mate_chr = record.INFO.get("CHR2")
                mate_pos = record.INFO.get("END") if mate_chr else None
                orientation = mate_orientation = None
            row = {
                "variant": variant,
                "chr": chromosome,
                "pos": position,
                "sv_type": record.INFO.get("SVTYPE") or "BND",
                "end": record.INFO.get("END"),
                "sv_length": sv_length,
                "cipos": record.INFO.get("CIPOS"),
                "ciend": record.INFO.get("CIEND"),
                "imprecise": record.INFO.get("IMPRECISE"),
                "vcf_ids": record.ID or None,
                "mate_ids": mate_ids,
                "event": record.INFO.get("EVENT"),
                "breakend_alt": (
                    allele.serialize() if isinstance(allele, vcfpy.BreakEnd) else None
                ),
                "mate_chr": mate_chr,
                "mate_pos": mate_pos,
                "orientation": orientation,
                "mate_orientation": mate_orientation,
                "repeat_unit": record.INFO.get("RU"),
                "reference_repeat_count": record.INFO.get("REF_RUC"),
                "alternate_repeat_count": record.INFO.get("ALT_RUC"),
                "info": record.INFO,
            }
            if variant in seen:
                if seen[variant] != row:
                    raise ValueError(f"Conflicting SV records for variant {variant}")
                continue
            seen[variant] = row
            yield row
