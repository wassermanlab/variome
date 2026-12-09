from itertools import chain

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
            row = {
                "variant": variant,
                "chr": chromosome,
                "pos": position,
                "sv_type": record.INFO["SVTYPE"],
                "info": record.INFO,
            }
            if variant in seen:
                if seen[variant] != row:
                    raise ValueError(f"Conflicting SV records for variant {variant}")
                continue
            seen[variant] = row
            yield row
