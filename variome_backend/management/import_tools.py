import enum
import logging
import csv
import sys
from datetime import datetime
from collections import defaultdict
from dataclasses import dataclass

from pathlib import Path

from django.db.models import IntegerField, Q, F, Value as V
from django.db.models.functions import Substr, StrIndex, Cast
from django.db import connection, transaction
from django.core.management.color import no_style

import variome_backend.library.models as bvlmodels

log = logging.getLogger("management")


class ImportCode(enum.Enum):
    """Error and warning codes assigned when import messages are produced.

    Using an enum means grouping is exact (by enum identity) rather than
    relying on fragile post-hoc text parsing.
    """

    # ── Errors ────────────────────────────────────────────────────────────────
    BULK_CREATE_FAILED = "bulk create failed"
    COUNT_ERROR = "error counting objects"
    CSV_READ_ERROR = "CSV read error"
    GENE_NOT_FOUND = "gene not found"
    MISSING_REQUIRED_FIELD = "required field missing"
    OBJECT_CREATE_FAILED = "object creation failed"
    OBJECT_UPDATE_FAILED = "object update failed"
    OBJECT_UPSERT_FAILED = "object create/update failed"
    SEVERITY_NOT_FOUND = "severity not found"
    UNEXPECTED_UPDATE_COUNT = "unexpected number of rows updated"
    VARIANT_NOT_FOUND = "variant not found"
    VARIANT_TRANSCRIPT_NOT_FOUND = "variant transcript not found"

    # ── Warnings ──────────────────────────────────────────────────────────────
    PROCESSING_LIMIT_HIT = "processing stopped at limit"
    UNCLEANABLE_ROW = "row skipped due to uncleanable data"


@dataclass
class ImportMessage:
    """A single import error or warning with an associated code.

    The *code* is used to group similar messages during output formatting.
    The *detail* string provides human-readable context for the specific
    occurrence.
    """

    code: ImportCode
    detail: str

    def __str__(self) -> str:
        return self.detail


@dataclass
class ImportCounts:
    processed: int = 0
    created: int = 0
    updated: int = 0
    skipped: int = 0
    failed: int = 0
    deleted: int = 0

    def __add__(self, other):
        return ImportCounts(
            *(
                getattr(self, field) + getattr(other, field)
                for field in (
                    "processed",
                    "created",
                    "updated",
                    "skipped",
                    "failed",
                    "deleted",
                )
            )
        )

    def __str__(self):
        return (
            f"processed={self.processed}, created={self.created}, "
            f"updated={self.updated}, skipped={self.skipped}, "
            f"failed={self.failed}, deleted={self.deleted}"
        )


def format_duration(seconds):
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    return f"{hours}h {minutes}m {seconds % 60:.1f}s"


def format_import_counts(counts_map, errors_map, durations_map=None):
    """Format per-run counts with right-aligned numeric columns.

    If *durations_map* (table name -> seconds) is given, a Duration column is
    appended.
    """
    if not counts_map:
        return []
    fields = ("processed", "created", "updated", "skipped", "failed", "deleted")
    name_width = max(len("Table"), *(len(name) for name in counts_map))
    values = {
        name: [
            f"{getattr(counts, field):,}" if counts is not None else "-"
            for field in fields
        ]
        for name, counts in counts_map.items()
    }
    if durations_map is not None:
        fields += ("duration",)
        for name, row in values.items():
            seconds = durations_map.get(name)
            row.append(format_duration(seconds) if seconds is not None else "-")
    widths = [
        max(len(field.title()), *(len(row[index]) for row in values.values()))
        for index, field in enumerate(fields)
    ]
    lines = [
        f"   {'Table':<{name_width}}  "
        + "  ".join(f"{field.title():>{width}}" for field, width in zip(fields, widths))
    ]
    for name, counts in counts_map.items():
        failed = counts is None or counts.failed > 0 or bool(errors_map.get(name))
        icon = "❌" if failed else "✅"
        line = f"{icon} {name:<{name_width}}  " + "  ".join(
            f"{value:>{width}}" for value, width in zip(values[name], widths)
        )
        if counts is None:
            line += "  FAILED; table rolled back, counts unavailable"
        lines.append(line)
    return lines


# Number of example messages shown per group before truncating
_MESSAGES_SHOWN_PER_GROUP = 10


def format_messages(messages, log_all=False):
    """Return a list of output lines for *messages* (errors or warnings).

    Messages are grouped by :attr:`ImportMessage.code`.  At most
    ``_MESSAGES_SHOWN_PER_GROUP`` examples are shown per group; a summary
    line is appended for any truncated group.

    Pass *log_all=True* to skip grouping and show every message.
    """
    if not messages:
        return []
    if log_all:
        return [f"* {m}" for m in messages]

    groups = defaultdict(list)
    for msg in messages:
        groups[msg.code].append(msg)

    lines = []
    for msgs in groups.values():
        shown = msgs[:_MESSAGES_SHOWN_PER_GROUP]
        lines.extend(f"* {m}" for m in shown)
        remaining = len(msgs) - len(shown)
        if remaining:
            lines.append(
                f"  ... {remaining} more similar -- "
                "run with --log-all-errors to see all"
            )
    return lines


format_errors = format_messages


class bvlDialect(csv.excel_tab):
    pass


class Importer:
    """Abstract base class for importers which will import
    data from .tsv or similar files"""

    # Object names for an importer - taken from model._meta if not overridden
    object_name = None
    object_name_plural = None

    # The string to use as a path component in standard input file path
    path_component = None

    # CSV dialect to use (override if a particular importer needs to)
    csv_dialect = bvlDialect

    # Set this when debugging, if you want to stop after a certain number of input rows
    # have been processed
    limit = None

    delete = False

    def __init__(self, options):
        if getattr(self, "model", None) is None:
            raise NotImplementedError(
                "Subclasses of Importer must set 'model' attribute on class"
            )
        if self.object_name is None:
            self.object_name = self.model._meta.verbose_name
        if self.object_name_plural is None:
            self.object_name_plural = self.model._meta.verbose_name_plural

        # Base path to input data
        self.path = Path(options["path"])

        self.batch_size = options["batchsize"]

        self.dedupe_cache_window = options["dedupe_cache_window"]

        # Whether to show progress indication
        self.progress = options["progress"]
        self.show_timings = options.get("show_timings", True)
        self.show_cache_messages = options.get("show_cache_messages", True)

        # Whether to bail out after first error
        self.failfast = options["failfast"]

        # Whether to update existing records (else ignore input for
        # rows which exist in DB)
        self.update_existing = not options["ignore-existing"]

        # Whether to use batch mode (it's an order of magnitude or more faster)
        self.batch = options["batch"]

        self.delete = options["delete"]

        self.delimiter = "-" if options["out_hyphens"] else "_"
        self.counts = ImportCounts()

    def get_input_path(self):
        """Get input path for this data type. May use self.path_component to
        build path"""
        if self.path_component is None:
            raise NotImplementedError(
                "Subclass of Importer must set path_component attribute"
            )
        return self.path / self.path_component / f"{self.path_component}.tsv"

    def populate_caches(self):
        """Populate any caches that will be required during import process"""
        pass

    def clean_data(self, row):
        """Clean the input data in row & return cleaned row.
        Default implementation returns input row as-is"""
        return True, row

    def upsert(self, **kwargs):
        if self.update_existing:
            return self.model.objects.update_or_create(**kwargs)
        return self.model.objects.get_or_create(**kwargs)

    @transaction.atomic
    def import_data(self, row_iter=None):
        """Load objects from a row iterator or from the TSV file for this importer.

        Args:
            row_iter: Optional iterator/generator yielding dict rows. When provided,
                      the TSV file is not read; rows come directly from the caller
                      (e.g. a VCF CallFilter's getTableRows() generator). When
                      omitted, the importer reads from its configured TSV file path.

        Returns:
            Errors, warnings, and per-run ImportCounts (before any caller rollback).
        """
        self.counts = ImportCounts()
        if self.delete:
            _, deleted = self.model.objects.all().delete()
            self.counts.deleted = deleted.get(self.model._meta.label, 0)
            sequence_sql = connection.ops.sequence_reset_sql(no_style(), [self.model])
            with connection.cursor() as cursor:
                for sql in sequence_sql:
                    cursor.execute(sql)
        errors = []
        warnings = []
        self.populate_caches()
        self._row_num = 0

        if row_iter is None:
            input_file = self.get_input_path()
            with open(input_file, newline="") as f:
                self.reader = csv.DictReader(f, dialect=self.csv_dialect)
                errors, warnings, _ = self._process_rows(
                    self.reader, errors, warnings, use_csv_reader=True
                )
        else:
            errors, warnings, _ = self._process_rows(
                row_iter, errors, warnings, use_csv_reader=False
            )

        return errors, warnings, self.counts

    def _process_rows(self, row_iter, errors, warnings, use_csv_reader=False):
        """Process rows from the given iterator, writing to the database.

        Returns (errors, warnings, n_count).
        """
        bulk_create = []
        now_time = datetime.now()

        def flush_creates():
            try:
                with transaction.atomic():
                    self.model.objects.bulk_create(bulk_create)
                self.counts.created += len(bulk_create)
                return True
            except Exception as e:
                self.counts.failed += len(bulk_create)
                errors.append(
                    ImportMessage(
                        ImportCode.BULK_CREATE_FAILED,
                        f"error in bulk create of {self.object_name_plural} "
                        f"({len(bulk_create)} rows, ending at input row {self._row_num}): {e}",
                    )
                )
                return False
            finally:
                bulk_create.clear()

        try:
            for row in row_iter:
                if use_csv_reader:
                    self._row_num = self.reader.line_num
                else:
                    self._row_num = self.counts.processed + 1
                if self.progress and self._row_num % 1000 == 0:
                    now_time2 = datetime.now()
                    timing = (
                        f" (took {(now_time2 - now_time).total_seconds()} seconds)"
                        if self.show_timings
                        else ""
                    )
                    sys.stderr.write(f"{self.object_name} {self._row_num}{timing}...\n")
                    now_time = datetime.now()
                if self.limit is not None and self.limit < self._row_num:
                    warnings.append(
                        ImportMessage(
                            ImportCode.PROCESSING_LIMIT_HIT,
                            f"stopped processing after limit ({self.limit}) hit",
                        )
                    )
                    break
                self.counts.processed += 1
                success, obj = self.clean_data(row)
                if success:
                    row = obj
                else:
                    self.counts.skipped += 1
                    for msg in obj:
                        warnings.append(
                            ImportMessage(
                                ImportCode.UNCLEANABLE_ROW,
                                f"row {self._row_num}: {msg}",
                            )
                        )
                    continue
                if self.batch:
                    if not self.check_existing(row):
                        success, obj = self.created_row_object(row)
                        if success:
                            bulk_create.append(obj)
                        else:
                            self.counts.failed += 1
                            errors.append(obj)
                            if self.failfast:
                                return errors, warnings, self.counts.processed
                    elif self.update_existing:
                        with transaction.atomic():
                            success, obj = self.update(row)
                            if not success:
                                transaction.set_rollback(True)
                        if success:
                            self.counts.updated += 1
                        if not success:
                            self.counts.failed += 1
                            errors.append(obj)
                            if self.failfast:
                                return errors, warnings, self.counts.processed
                    else:
                        self.counts.skipped += 1
                else:
                    with transaction.atomic():
                        success, obj = self.update_or_create(row)
                        if not success:
                            transaction.set_rollback(True)
                    if success:
                        _, created = obj
                        if created:
                            self.counts.created += 1
                        elif self.update_existing:
                            self.counts.updated += 1
                        else:
                            self.counts.skipped += 1
                    if not success:
                        self.counts.failed += 1
                        errors.append(obj)
                        if self.failfast:
                            return errors, warnings, self.counts.processed

                if len(bulk_create) >= self.batch_size:
                    if not flush_creates() and self.failfast:
                        return errors, warnings, self.counts.processed
            # Run out of input rows, tidy up outstanding create/updates
            if bulk_create:
                flush_creates()
        except csv.Error as e:
            errors.append(
                ImportMessage(
                    ImportCode.CSV_READ_ERROR,
                    f"error reading row {self._row_num}: {e}",
                )
            )
        finally:
            # Fail-fast can leave accepted rows that never reached a bulk insert.
            self.counts.skipped += len(bulk_create)
        return errors, warnings, self.counts.processed


class SeverityImporter(Importer):
    """Importer class to locate the severities data file and load severities from it"""

    model = bvlmodels.Severity
    path_component = "severities"

    def get_input_path(self):
        return self.path / f"{self.path_component}.tsv"

    def populate_caches(self):
        # This costs a bit at startup but is necessary to enable bulk creates, which
        # speed up creation by ~ an order of magnitude
        #
        # str() needed as input we're comparing to will be str
        self.existing = {
            str(obj["severity_number"]): obj["pk"]
            for obj in self.model.objects.values("severity_number", "pk")
        }

    def check_existing(self, row):
        """Return true is row represents an object that already exists in
        the database (i.e. if update rather than create is needed)"""
        return row["severity_number"] in self.existing

    def created_row_object(self, row):
        """Create a new object to represent the row supplied.
        Return True, object on success or False, ImportMessage on failure"""
        try:
            return True, self.model(
                severity_number=row["severity_number"],
                consequence=row["consequence"],
            )
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_CREATE_FAILED,
                f"error creating {self.object_name} object for bulk create "
                f"from line {self._row_num}: {e}",
            )

    def update(self, row):
        """Update the existing object in the DB for the supplied row.
        Return True, 1 on success or False, ImportMessage on failure"""
        # This is significantly *faster* than doing bulk updates
        try:
            updated = self.model.objects.filter(
                severity_number=row["severity_number"]
            ).update(
                consequence=row["consequence"],
            )
            if updated != 1:
                return False, ImportMessage(
                    ImportCode.UNEXPECTED_UPDATE_COUNT,
                    f"error, updated {updated} DB rows from line {self._row_num}",
                )
            return True, updated
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPDATE_FAILED,
                f"error updating {self.object_name} object from "
                f"line {self._row_num}: {e}",
            )

    def update_or_create(self, row):
        """Use foo.objects.update_or_create() to update or create the entry for
        the supplied row in DB.
        Return True, (obj, created) on success or False, ImportMessage on failure"""
        # int(float(foo)) to convert possible scientific notation to int.
        try:
            obj, created = self.upsert(
                severity_number=row["severity_number"],
                defaults={
                    "consequence": row["consequence"],
                },
            )
            return True, (obj, created)
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPSERT_FAILED,
                f"error creating/updating {self.object_name} from "
                f"line {self._row_num}: {e}",
            )


class GeneImporter(Importer):
    """Importer class to locate the genes data file and load genes from it"""

    model = bvlmodels.Gene
    path_component = "genes"

    def populate_caches(self):
        # This costs a bit at startup but is necessary to enable bulk creates, which
        # speed up creation by ~ an order of magnitude
        self.existing = {
            obj["short_name"]: obj["pk"]
            for obj in self.model.objects.values("short_name", "pk")
        }

    def check_existing(self, row):
        """Return true is row represents an object that already exists in
        the database (i.e. if update rather than create is needed)"""
        return row["short_name"] in self.existing

    def created_row_object(self, row):
        """Create a new object to represent the row supplied.
        Return True, object on success or False, ImportMessage on failure"""
        try:
            return True, self.model(
                short_name=row["short_name"],
            )
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_CREATE_FAILED,
                f"error creating {self.object_name} object for bulk create "
                f"from line {self._row_num}: {e}",
            )

    def update(self, row):
        """Update the existing object in the DB for the supplied row.
        Return True, 1 on success or False, ImportMessage on failure"""
        # No update possible with single field. No-op.
        return True, 1

    def update_or_create(self, row):
        """Use foo.objects.update_or_create() to update or create the entry for
        the supplied row in DB.
        Return True, (obj, created) on success or False, ImportMessage on failure"""
        # int(float(foo)) to convert possible scientific notation to int.
        try:
            obj, created = self.upsert(
                short_name=row["short_name"],
            )
            return True, (obj, created)
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPSERT_FAILED,
                f"error creating/updating {self.object_name} from "
                f"line {self._row_num}: {e}",
            )


class VariantImporter(Importer):
    """Importer class to locate the variants data file and load variants from it"""

    model = bvlmodels.Variant
    path_component = "variants"
    variant_id_length = model._meta.get_field("variant_id").max_length

    def populate_caches(self):
        # This costs a bit at startup but is necessary to enable bulk creates, which
        # speed up creation by ~ an order of magnitude
        self.existing = {
            obj["variant_id"]: obj["pk"]
            for obj in self.model.objects.values("variant_id", "pk")
        }

    def check_existing(self, row):
        """Return true if row represents an object that already exists in
        the database (i.e. if update rather than create is needed)"""
        return row["variant_id"] in self.existing

    def clean_data(self, row):
        """Clean the input data in row & return cleaned row"""
        for field in ("filter",):
            if row[field] == ".":
                row[field] = ""
        if len(row["variant_id"]) > self.variant_id_length:
            return False, ["variant ID longer than max_length"]
        if row.get("var_type") == "SNP":
            row["var_type"] = "SNV"
        return True, row

    def created_row_object(self, row):
        """Create a new object to represent the row supplied.
        Return True, object on success or False, ImportMessage on failure"""
        try:
            return True, self.model(
                variant_id=row["variant_id"],
                var_type=row["var_type"],
                filter=row["filter"],
            )
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_CREATE_FAILED,
                f"error creating {self.object_name} object for bulk create "
                f"from line {self._row_num}: {e}",
            )

    def update(self, row):
        """Update the existing object in the DB for the supplied row.
        Return True, 1 on success or False, ImportMessage on failure"""
        # This is significantly *faster* than doing bulk updates
        try:
            updated = self.model.objects.filter(variant_id=row["variant_id"]).update(
                var_type=row["var_type"],
                filter=row["filter"],
            )
            if updated != 1:
                return False, ImportMessage(
                    ImportCode.UNEXPECTED_UPDATE_COUNT,
                    f"error, updated {updated} DB rows from line {self._row_num}",
                )
            return True, updated
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPDATE_FAILED,
                f"error updating {self.object_name} object from "
                f"line {self._row_num}: {e}",
            )

    def update_or_create(self, row):
        """Use foo.objects.update_or_create() to update or create the entry for
        the supplied row in DB.
        Return True, (obj, created) on success or False, ImportMessage on failure"""
        # int(float(foo)) to convert possible scientific notation to int
        try:
            obj, created = self.upsert(
                variant_id=row["variant_id"],
                defaults={
                    "var_type": row["var_type"],
                    "filter": row["filter"],
                },
            )
            return True, (obj, created)
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPSERT_FAILED,
                f"error creating/updating {self.object_name} from "
                f"line {self._row_num}: {e}",
            )


class TranscriptImporter(Importer):
    """Importer class to locate the transcripts data file and load transcripts from it"""

    model = bvlmodels.Transcript
    path_component = "transcripts"

    def clean_data(self, row):
        """Clean the input data in row & return cleaned row"""
        for field in ("gene",):
            if row[field] in (".", "NA"):
                row[field] = None
        if row["transcript_id"] in (".", "NA", ""):
            return False, [f"transcript ID missing: got {row['transcript_id']} "]
        return True, row

    def populate_caches(self):
        # This costs a bit at startup but is necessary to enable bulk creates, which
        # speed up creation by ~ an order of magnitude
        self.existing = {
            obj["transcript_id"]: obj["pk"]
            for obj in self.model.objects.values("transcript_id", "pk")
        }
        # This costs around 10s at startup (with 6.5M records) and a bunch of RAM, but
        # approximately doubles the speed of updates
        self.genes = {
            obj["short_name"]: obj["pk"]
            for obj in bvlmodels.Gene.objects.values("pk", "short_name")
        }

    def check_existing(self, row):
        """Return true is row represents an object that already exists in
        the database (i.e. if update rather than create is needed)"""
        return row["transcript_id"] in self.existing

    def created_row_object(self, row):
        """Create a new object to represent the row supplied.
        Return True, object on success or False, ImportMessage on failure"""
        if row["gene"] is None or row["gene"] == "":
            gene = None
        else:
            gene = self.genes.get(row["gene"], None)
            if gene is None:
                return False, ImportMessage(
                    ImportCode.GENE_NOT_FOUND,
                    f"error creating {self.object_name} object {row['transcript_id']} "
                    f"for bulk create from line {self._row_num}: "
                    f"gene {row['gene']} not found",
                )
        try:
            return True, self.model(
                transcript_id=row["transcript_id"],
                gene_id=gene,
                transcript_type=row["transcript_type"],
                tsl=row["tsl"],
                biotype=row["biotype"],
            )
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_CREATE_FAILED,
                f"error creating {self.object_name} object {row['transcript_id']} "
                f"for bulk create from line {self._row_num}: {e}",
            )

    def update(self, row):
        """Update the existing object in the DB for the supplied row.
        Return True, 1 on success or False, ImportMessage on failure"""
        # This is significantly *faster* than doing bulk updates
        try:
            if row["gene"] is None or row["gene"] == "":
                gene = None
            else:
                gene = self.genes.get(row["gene"], None)
                if gene is None:
                    return False, ImportMessage(
                        ImportCode.GENE_NOT_FOUND,
                        f"error updating {self.object_name} object {row['transcript_id']} "
                        f"from line {self._row_num}: gene {row['gene']} not found",
                    )
            updated = self.model.objects.filter(
                transcript_id=row["transcript_id"]
            ).update(
                gene_id=gene,
                transcript_type=row["transcript_type"],
                tsl=row["tsl"],
                biotype=row["biotype"],
            )
            if updated != 1:
                return False, ImportMessage(
                    ImportCode.UNEXPECTED_UPDATE_COUNT,
                    f"error, updated {updated} DB rows for {self.object_name} "
                    f"{row['transcript_id']} from line {self._row_num}",
                )
            return True, updated
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPDATE_FAILED,
                f"error updating {self.object_name} object {row['transcript_id']} "
                f"from line {self._row_num}: {e}",
            )

    def update_or_create(self, row):
        """Use foo.objects.update_or_create() to update or create the entry for
        the supplied row in DB.
        Return True, (obj, created) on success or False, ImportMessage on failure"""
        # int(float(foo)) to convert possible scientific notation to int.
        try:
            obj, created = self.upsert(
                transcript_id=row["transcript_id"],
                defaults={
                    "gene_id": self.genes[row["gene"]],
                    "transcript_type": row["transcript_type"],
                    "tsl": row["tsl"],
                    "biotype": row["biotype"],
                },
            )
            return True, (obj, created)
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPSERT_FAILED,
                f"error creating/updating {self.object_name} {row['transcript_id']} "
                f"from line {self._row_num}: {e}",
            )


class SNVImporter(Importer):
    """Importer class to locate the SNV data file and load SNVs from it"""

    model = bvlmodels.SNV
    path_component = "snvs"

    def populate_caches(self):
        # This costs a bit at startup but is necessary to enable bulk creates, which
        # speed up creation by ~ an order of magnitude
        self.existing = {
            obj["variant__variant_id"]: obj["variant_id"]
            for obj in self.model.objects.values("variant__variant_id", "variant_id")
        }
        # This costs around 10s at startup (with 6.5M records) and a bunch of RAM, but
        # approximately doubles the speed of updates
        self.variants = {
            obj["variant_id"]: obj["pk"]
            for obj in bvlmodels.Variant.objects.values("pk", "variant_id")
        }

    def clean_data(self, row):
        """Clean the input data in row & return cleaned row"""
        for field in (
            "cadd_intr",
            "dbsnp_url",
            "dbsnp_id",
            "ucsc_url",
            "ensembl_url",
            "clinvar_url",
            "gnomad_url",
        ):
            if row[field] == ".":
                row[field] = ""
        for field in ("cadd_score", "clinvar_vcv", "splice_ai"):
            if row[field] == ".":
                row[field] = None
        for field in ("ref", "alt"):
            field_len = self.model._meta.get_field(field).max_length
            if len(row[field]) > field_len:
                return False, [f"{field} longer than max_length allows"]
        return True, row

    def check_existing(self, row):
        """Return true is row represents an object that already exists in
        the database (i.e. if update rather than create is needed)"""
        return row["variant"] in self.existing

    def created_row_object(self, row):
        """Create a new object to represent the row supplied.
        Return True, object on success or False, ImportMessage on failure"""
        try:
            return True, self.model(
                variant_id=self.variants[row["variant"]],
                type=row["type"],
                length=row["length"],
                chr=row["chr"],
                pos=int(float(row["pos"])),
                ref=row["ref"],
                alt=row["alt"],
                cadd_intr=row["cadd_intr"],
                cadd_score=row["cadd_score"],
                dbsnp_url=row["dbsnp_url"],
                dbsnp_id=row["dbsnp_id"],
                ucsc_url=row["ucsc_url"],
                ensembl_url=row["ensembl_url"],
                clinvar_vcv=row["clinvar_vcv"],
                clinvar_url=row["clinvar_url"],
                gnomad_url=row["gnomad_url"],
                splice_ai=row["splice_ai"],
            )
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_CREATE_FAILED,
                f"error creating {self.object_name} object for bulk create for "
                f"variant {row['variant']} from line {self._row_num}: {e}",
            )

    def update(self, row):
        """Update the existing object in the DB for the supplied row.
        Return True, 1 on success or False, ImportMessage on failure"""
        # This is significantly *faster* than doing bulk updates
        try:
            updated = self.model.objects.filter(
                variant_id=self.variants[row["variant"]]
            ).update(
                type=row["type"],
                length=row["length"],
                chr=row["chr"],
                pos=int(float(row["pos"])),
                ref=row["ref"],
                alt=row["alt"],
                cadd_intr=row["cadd_intr"],
                cadd_score=row["cadd_score"],
                dbsnp_url=row["dbsnp_url"],
                dbsnp_id=row["dbsnp_id"],
                ucsc_url=row["ucsc_url"],
                ensembl_url=row["ensembl_url"],
                clinvar_vcv=row["clinvar_vcv"],
                clinvar_url=row["clinvar_url"],
                gnomad_url=row["gnomad_url"],
                splice_ai=row["splice_ai"],
            )
            if updated != 1:
                return False, ImportMessage(
                    ImportCode.UNEXPECTED_UPDATE_COUNT,
                    f"error, updated {updated} DB rows for variant {row['variant']} "
                    f"from line {self._row_num}",
                )
            return True, updated
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPDATE_FAILED,
                f"error updating {self.object_name} object for variant "
                f"{row['variant']} from line {self._row_num}: {e}",
            )

    def update_or_create(self, row):
        """Use foo.objects.update_or_create() to update or create the entry for
        the supplied row in DB.
        Return True, (obj, created) on success or False, ImportMessage on failure"""
        # int(float(foo)) to convert possible scientific notation to int.
        try:
            obj, created = self.upsert(
                variant_id=self.variants[row["variant"]],
                defaults={
                    "type": row["type"],
                    "length": row["length"],
                    "chr": row["chr"],
                    "pos": int(float(row["pos"])),
                    "ref": row["ref"],
                    "alt": row["alt"],
                    "cadd_intr": row["cadd_intr"],
                    "cadd_score": row["cadd_score"],
                    "dbsnp_url": row["dbsnp_url"],
                    "dbsnp_id": row["dbsnp_id"],
                    "ucsc_url": row["ucsc_url"],
                    "ensembl_url": row["ensembl_url"],
                    "clinvar_vcv": row["clinvar_vcv"],
                    "clinvar_url": row["clinvar_url"],
                    "gnomad_url": row["gnomad_url"],
                    "splice_ai": row["splice_ai"],
                },
            )
            return True, (obj, created)
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPSERT_FAILED,
                f"error creating/updating {self.object_name} for variant "
                f"{row['variant']} from line {self._row_num}: {e}",
            )


class MTImporter(SNVImporter):
    """Import mitochondrial metadata using the shared variant lookup machinery."""

    model = bvlmodels.MT
    path_component = "mts"

    def clean_data(self, row):
        row = dict(row)
        for field in self.model._meta.fields:
            if field.name in row and row[field.name] == ".":
                row[field.name] = None if field.null else ""
        if row.get("clinvar_vcv") not in (None, ""):
            row["clinvar_vcv"] = str(row["clinvar_vcv"]).removeprefix("VCV")
        return True, row

    def _values(self, row):
        return {key: value for key, value in row.items() if key != "variant"}

    def created_row_object(self, row):
        try:
            return True, self.model(
                variant_id=self.variants[row["variant"]], **self._values(row)
            )
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_CREATE_FAILED,
                f"error creating {self.object_name} for {row['variant']}: {e}",
            )

    def update(self, row):
        try:
            count = self.model.objects.filter(
                variant_id=self.variants[row["variant"]]
            ).update(**self._values(row))
            if count != 1:
                return False, ImportMessage(
                    ImportCode.UNEXPECTED_UPDATE_COUNT,
                    f"expected one {self.object_name} for {row['variant']}, found {count}",
                )
            return True, count
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPDATE_FAILED,
                f"error updating {self.object_name} for {row['variant']}: {e}",
            )

    def update_or_create(self, row):
        try:
            obj, created = self.upsert(
                variant_id=self.variants[row["variant"]],
                defaults=self._values(row),
            )
            return True, (obj, created)
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPSERT_FAILED,
                f"error saving {self.object_name} for {row['variant']}: {e}",
            )


class MtVariomeFrequencyImporter(MTImporter):
    model = bvlmodels.MtVariomeFrequency
    path_component = "mt_variome_frequencies"


class MtGnomadFrequencyImporter(MTImporter):
    model = bvlmodels.MtGnomadFrequency
    path_component = "mt_gnomad_frequencies"


class SVImporter(MTImporter):
    model = bvlmodels.SV
    path_component = "svs"


class GVFImporter(Importer):
    """Importer class to locate the GVF data file and load GVFs from it"""

    model = bvlmodels.GenomicVariomeFrequency
    path_component = "genomic_variome_frequencies"

    def populate_caches(self):
        # This costs a bit at startup but is necessary to enable bulk creates, which
        # speed up creation by ~ an order of magnitude
        self.existing = {
            obj["variant__variant_id"]: obj["variant_id"]
            for obj in self.model.objects.values("variant__variant_id", "variant_id")
        }
        # This costs around 10s at startup (with 6.5M records) and a bunch of RAM, but
        # approximately doubles the speed of updates
        self.variants = {
            obj["variant_id"]: obj["pk"]
            for obj in bvlmodels.Variant.objects.values("pk", "variant_id")
        }

    def clean_data(self, row):
        """Clean the input data in row & return cleaned row"""
        for field in (
            "an_xx",
            "an_xy",
            "af_tot",
            "af_xx",
            "af_xy",
            "ac_tot",
            "ac_xx",
            "ac_xy",
            "hom_tot",
            "hom_xx",
            "hom_xy",
            "hemi_tot",
            "hemi_xx",
            "hemi_xy",
        ):
            if row[field] in (".", "NA"):
                row[field] = None
        for field in ("an_tot",):
            if row[field] in (".", "NA"):
                return False, [f"variant {row['variant']} has an_tot '{row[field]}'"]
        return True, row

    def check_existing(self, row):
        """Return true is row represents an object that already exists in
        the database (i.e. if update rather than create is needed)"""
        return row["variant"] in self.existing

    def created_row_object(self, row):
        """Create a new object to represent the row supplied.
        Return True, object on success or False, ImportMessage on failure"""
        try:
            return True, self.model(
                variant_id=self.variants[row["variant"]],
                af_tot=row["af_tot"],
                ac_tot=row["ac_tot"],
                an_tot=row["an_tot"],
                hom_tot=row["hom_tot"],
                hom_xx=row["hom_xx"],
                hom_xy=row["hom_xy"],
                hemi_tot=row["hemi_tot"],
                hemi_xx=row["hemi_xx"],
                hemi_xy=row["hemi_xy"],
                quality=row["quality"],
                an_xx=row["an_xx"],
                an_xy=row["an_xy"],
                af_xx=row["af_xx"],
                af_xy=row["af_xy"],
                ac_xx=row["ac_xx"],
                ac_xy=row["ac_xy"],
            )
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_CREATE_FAILED,
                f"error creating {self.object_name} object for bulk create for "
                f"variant {row['variant']} from line {self._row_num}: {e}",
            )

    def update(self, row):
        """Update the existing object in the DB for the supplied row.
        Return True, 1 on success or False, ImportMessage on failure"""
        # This is significantly *faster* than doing bulk updates
        try:
            updated = self.model.objects.filter(
                variant_id=self.variants[row["variant"]]
            ).update(
                af_tot=row["af_tot"],
                ac_tot=row["ac_tot"],
                an_tot=row["an_tot"],
                hom_tot=row["hom_tot"],
                hom_xx=row["hom_xx"],
                hom_xy=row["hom_xy"],
                hemi_tot=row["hemi_tot"],
                hemi_xx=row["hemi_xx"],
                hemi_xy=row["hemi_xy"],
                quality=row["quality"],
            )
            if updated != 1:
                return False, ImportMessage(
                    ImportCode.UNEXPECTED_UPDATE_COUNT,
                    f"error, updated {updated} DB rows for variant "
                    f"{row['variant']} from line {self._row_num}",
                )
            return True, updated
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPDATE_FAILED,
                f"error updating {self.object_name} object for variant "
                f"{row['variant']} from line {self._row_num}: {e}",
            )

    def update_or_create(self, row):
        """Use foo.objects.update_or_create() to update or create the entry for
        the supplied row in DB.
        Return True, (obj, created) on success or False, ImportMessage on failure"""
        # int(float(foo)) to convert possible scientific notation to int
        try:
            obj, created = self.upsert(
                variant_id=self.variants[row["variant"]],
                defaults={
                    "af_tot": row["af_tot"],
                    "ac_tot": row["ac_tot"],
                    "an_tot": row["an_tot"],
                    "hom_tot": row["hom_tot"],
                    "hom_xx": row["hom_xx"],
                    "hom_xy": row["hom_xy"],
                    "hemi_tot": row["hemi_tot"],
                    "hemi_xx": row["hemi_xx"],
                    "hemi_xy": row["hemi_xy"],
                    "quality": row["quality"],
                },
            )
            return True, (obj, created)
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPSERT_FAILED,
                f"error creating/updating {self.object_name} for variant "
                f"{row['variant']} from line {self._row_num}: {e}",
            )


class GGFImporter(Importer):
    """Importer class to locate the GGF data file and load GGFs from it"""

    model = bvlmodels.GenomicGnomadFrequency
    path_component = "genomic_gnomad_frequencies"

    def populate_caches(self):
        # This costs a bit at startup but is necessary to enable bulk creates, which
        # speed up creation by ~ an order of magnitude
        self.existing = {
            obj["variant__variant_id"]: obj["variant_id"]
            for obj in self.model.objects.values("variant__variant_id", "variant_id")
        }
        # This costs around 10s at startup (with 6.5M records) and a bunch of RAM, but
        # approximately doubles the speed of updates
        self.variants = {
            obj["variant_id"]: obj["pk"]
            for obj in bvlmodels.Variant.objects.values("pk", "variant_id")
        }

    def clean_data(self, row):
        """Clean the input data in row & return cleaned row"""
        for field in ("af_tot", "ac_tot", "hom_tot", "hemi_tot"):  # add hemi_tot too ??
            if row[field] in (".", "NA"):
                row[field] = None
        for field in ("an_tot",):
            if row[field] in (".", "NA"):
                return False, [f"variant {row['variant']} has {field} '{row[field]}'"]
        return True, row

    def check_existing(self, row):
        """Return true is row represents an object that already exists in
        the database (i.e. if update rather than create is needed)"""
        return row["variant"] in self.existing

    def created_row_object(self, row):
        """Create a new object to represent the row supplied.
        Return True, object on success or False, ImportMessage on failure"""
        try:
            return True, self.model(
                variant_id=self.variants[row["variant"]],
                af_tot=row["af_tot"],
                ac_tot=row["ac_tot"],
                an_tot=row["an_tot"],
                hom_tot=row["hom_tot"],
                hemi_tot=row["hemi_tot"],
            )
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_CREATE_FAILED,
                f"error creating {self.object_name} object for bulk create for "
                f"variant {row['variant']} from line {self._row_num}: {e}",
            )

    def update(self, row):
        """Update the existing object in the DB for the supplied row.
        Return True, 1 on success or False, ImportMessage on failure"""
        # This is significantly *faster* than doing bulk updates
        try:
            updated = self.model.objects.filter(
                variant_id=self.variants[row["variant"]]
            ).update(
                af_tot=row["af_tot"],
                ac_tot=row["ac_tot"],
                an_tot=row["an_tot"],
                hom_tot=row["hom_tot"],
                hemi_tot=row["hemi_tot"],
            )
            if updated != 1:
                return False, ImportMessage(
                    ImportCode.UNEXPECTED_UPDATE_COUNT,
                    f"error, updated {updated} DB rows for variant {row['variant']} "
                    f"from line {self._row_num}",
                )
            return True, updated
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPDATE_FAILED,
                f"error updating {self.object_name} object for variant "
                f"{row['variant']} from line {self._row_num}: {e}",
            )

    def update_or_create(self, row):
        """Use foo.objects.update_or_create() to update or create the entry for
        the supplied row in DB.
        Return True, (obj, created) on success or False, ImportMessage on failure"""
        # int(float(foo)) to convert possible scientific notation to int.
        try:
            obj, created = self.upsert(
                variant_id=self.variants[row["variant"]],
                defaults={
                    "af_tot": row["af_tot"],
                    "ac_tot": row["ac_tot"],
                    "an_tot": row["an_tot"],
                    "hom_tot": row["hom_tot"],
                    "hemi_tot": row["hemi_tot"],
                },
            )
            return True, (obj, created)
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPSERT_FAILED,
                f"error creating/updating {self.object_name} for variant "
                f"{row['variant']} from line {self._row_num}: {e}",
            )


class VariantTranscriptImporter(Importer):
    """Importer class to locate the GGF data file and load GGFs from it"""

    model = bvlmodels.VariantTranscript
    path_component = "variants_transcripts"

    def populate_caches(self):
        self.noexisting = self.model.objects.count() == 0
        if not self.noexisting:
            self.current_chromosome = None
            self.existing = {}

        # Too demanding of RAM
        #
        # self.existing = {
        #     (
        #         obj["variant__variant_id"], obj["transcript__transcript_id"]
        #     ): (
        #         obj["pk"]
        #     )
        #     for obj in self.model.objects.values(
        #         "variant__variant_id",
        #         "transcript__transcript_id",
        #         "pk"
        #     )
        # }

        self.variants = {
            obj["variant_id"]: obj["pk"]
            for obj in bvlmodels.Variant.objects.values("pk", "variant_id")
        }
        self.transcripts = {
            obj["transcript_id"]: obj["pk"]
            for obj in bvlmodels.Transcript.objects.values("pk", "transcript_id")
        }

    def clean_data(self, row):
        """Clean the input data in row & return cleaned row"""
        novariant = False
        if row["variant"] == "":
            novariant = True
        if novariant:
            return (
                False,
                [f"transcript {row['transcript']} but variant missing from input"],
            )
        if row["transcript"] in ("", "NA", "."):
            row["transcript"] = None
        if row["hgvsc"] in ("", "NA", "."):
            row["hgvsc"] = ""

        return True, row

    def cache_chromosome(self, chromosome):
        q = Q(variant__variant_id__startswith=f"{chromosome}{self.delimiter}")
        qs = self.model.objects.filter(q).values(
            "variant__variant_id", "transcript__transcript_id", "pk"
        )
        self.existing = {
            (obj["variant__variant_id"], obj["transcript__transcript_id"]): (obj["pk"])
            for obj in qs
        }
        self.current_chromosome = chromosome

    def check_existing(self, row):
        """Return true if row represents an object that already exists in
        the database (i.e. if update rather than create is needed)"""
        if self.noexisting:
            return False
        chromosome, _ = row["variant"].split(self.delimiter, 1)
        if self.current_chromosome != chromosome:
            self.cache_chromosome(chromosome)
        return (row["variant"], row["transcript"]) in self.existing

    def created_row_object(self, row):
        """Create a new object to represent the row supplied.
        Return True, object on success or False, ImportMessage on failure"""
        variant = self.variants.get(row["variant"], None)
        if variant is None:
            return False, ImportMessage(
                ImportCode.VARIANT_NOT_FOUND,
                f"error creating {self.object_name} object {row['variant']} / "
                f"{row['transcript']} for bulk create from line "
                f"{self._row_num}: variant {row['variant']} not found",
            )
        transcript = self.transcripts.get(row["transcript"], None)

        try:
            return True, self.model(
                variant_id=variant,
                transcript_id=transcript,
                hgvsc=row["hgvsc"],
            )
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_CREATE_FAILED,
                f"error creating {self.object_name} object for bulk create for "
                f"variant {row['variant']} / transcript {row['transcript']} from "
                f"line {self._row_num}: {e}",
            )

    def update(self, row):
        """Update the existing object in the DB for the supplied row.
        Return True, 1 on success or False, ImportMessage on failure"""
        # This is significantly *faster* than doing bulk updates
        try:
            updated = self.model.objects.filter(
                variant_id=self.variants[row["variant"]],
                transcript_id=self.transcripts.get(row["transcript"]),
            ).update(
                hgvsc=row["hgvsc"],
            )
            if updated != 1:
                return False, ImportMessage(
                    ImportCode.UNEXPECTED_UPDATE_COUNT,
                    f"error, updated {updated} DB rows for variant "
                    f"{row['variant']} / transcript {row['transcript']} from "
                    f"line {self._row_num}",
                )
            return True, updated
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPDATE_FAILED,
                f"error updating {self.object_name} object for variant "
                f"{row['variant']} / transcript {row['transcript']} from "
                f"line {self._row_num}: {e}",
            )

    def update_or_create(self, row):
        """Use foo.objects.update_or_create() to update or create the entry for
        the supplied row in DB.
        Return True, (obj, created) on success or False, ImportMessage on failure"""
        # int(float(foo)) to convert possible scientific notation to int.
        try:
            obj, created = self.upsert(
                variant_id=self.variants[row["variant"]],
                transcript_id=self.transcripts.get(row["transcript"]),
                defaults={
                    "hgvsc": row["hgvsc"],
                },
            )
            return True, (obj, created)
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPSERT_FAILED,
                f"error creating/updating {self.object_name} for variant "
                f"{row['variant']} / transcript {row['transcript']} from "
                f"line {self._row_num}: {e}",
            )


class AnnotationImporter(Importer):
    """Importer class to locate the Variant Annotation data file
    and load Annotations from it"""

    model = bvlmodels.VariantAnnotation
    path_component = "variants_annotations"

    def populate_caches(self):
        self.noexisting = self.model.objects.count() == 0
        self.current_chromosome = None
        self.cached_position = 0
        self.existing = {}
        self.vts = {}

    def cache_chromosome(self, chromosome, position):
        if self.show_cache_messages:
            sys.stderr.write(
                f"Caching chromosome {chromosome} from positions: {position} to {position + self.dedupe_cache_window}\n"
            )
        end = position + self.dedupe_cache_window
        coordinates = Q(
            variant_id__in=bvlmodels.SNV.objects.filter(
                chr=chromosome, pos__range=(position, end)
            ).values("variant_id")
        ) | Q(
            variant_id__in=bvlmodels.SV.objects.filter(
                chr=chromosome, pos__range=(position, end)
            ).values("variant_id")
        )
        if chromosome == "M":
            coordinates |= Q(
                variant_id__in=bvlmodels.MT.objects.filter(
                    pos__range=(position, end)
                ).values("variant_id")
            )
        transcripts = bvlmodels.VariantTranscript.objects.filter(coordinates)
        if not self.noexisting:
            qs = self.model.objects.filter(
                variant_transcript__in=transcripts.values("pk")
            ).values(
                "variant_transcript__variant__variant_id",
                "variant_transcript__transcript__transcript_id",
                "pk",
            )
            self.existing = {
                (
                    obj["variant_transcript__variant__variant_id"],
                    obj["variant_transcript__transcript__transcript_id"],
                ): (obj["pk"])
                for obj in qs
            }

        qs = transcripts.values(
            "pk", "variant__variant_id", "transcript__transcript_id"
        )
        self.vts = {
            (obj["variant__variant_id"], obj["transcript__transcript_id"]): obj["pk"]
            for obj in qs
        }
        self.current_chromosome = chromosome
        self.cached_position = position

    def cache_variant(self, variant):
        transcripts = bvlmodels.VariantTranscript.objects.filter(
            variant__variant_id=variant
        )
        for obj in transcripts.values(
            "pk", "variant__variant_id", "transcript__transcript_id"
        ):
            key = (obj["variant__variant_id"], obj["transcript__transcript_id"])
            self.vts[key] = obj["pk"]
        if not self.noexisting:
            for obj in self.model.objects.filter(
                variant_transcript__in=transcripts.values("pk")
            ).values(
                "pk",
                "variant_transcript__variant__variant_id",
                "variant_transcript__transcript__transcript_id",
            ):
                key = (
                    obj["variant_transcript__variant__variant_id"],
                    obj["variant_transcript__transcript__transcript_id"],
                )
                self.existing[key] = obj["pk"]

    def check_existing(self, row):
        """Return true if row represents an object that already exists in
        the database (i.e. if update rather than create is needed)"""
        if self.noexisting:
            return False
        return (row["variant"], row["transcript"]) in self.existing

    def clean_data(self, row):
        """Clean the input data in row & return cleaned row"""
        errors = []
        if row["variant"] == "":
            errors.append(f"no variant specified")
        if row["transcript"] in ("", "NA", "."):
            row["transcript"] = None
        if errors:
            return False, errors
        if "_chromosome" in row and "_position" in row:
            chromosome, position = row["_chromosome"], row["_position"]
            if (
                self.current_chromosome != chromosome
                or not self.cached_position
                <= position
                <= self.cached_position + self.dedupe_cache_window
            ):
                self.cache_chromosome(chromosome, position)
        if (row["variant"], row["transcript"]) not in self.vts:
            self.cache_variant(row["variant"])
        if (row["variant"], row["transcript"]) not in self.vts:
            return (
                False,
                [
                    "variant transcript object not found to annotate variant "
                    f"{row['variant']} transcript {row['transcript']}"
                ],
            )
        if row["polyphen"] in ("", "NA", "."):
            row["polyphen"] = ""
        if row["sift"] in ("", "NA", "."):
            row["sift"] = ""
        if row["impact"] in ("", "NA", "."):
            row["impact"] = ""
        if row["hgvsp"] in ("", "NA", "."):
            row["hgvsp"] = ""

        return True, row

    def created_row_object(self, row):
        """Create a new object to represent the row supplied.
        Return True, object on success or False, ImportMessage on failure"""
        vt = self.vts.get((row["variant"], row["transcript"]), None)
        if vt is None:
            return False, ImportMessage(
                ImportCode.VARIANT_TRANSCRIPT_NOT_FOUND,
                "variant transcript object not found to annotate "
                f"variant {row['variant']} transcript {row['transcript']}",
            )
        try:
            return True, self.model(
                variant_transcript_id=vt,
                hgvsp=row["hgvsp"],
                polyphen=row["polyphen"],
                sift=row["sift"],
                impact=row["impact"],
            )
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_CREATE_FAILED,
                f"error creating object for bulk create of {self.object_name} for "
                f"variant {row['variant']} / transcript {row['transcript']} from "
                f"line {self._row_num}: {e}",
            )

    def update(self, row):
        """Update the existing object in the DB for the supplied row.
        Return True, 1 on success or False, ImportMessage on failure"""
        # This is significantly *faster* than doing bulk updates
        try:
            updated = self.model.objects.filter(
                variant_transcript_id=self.vts[(row["variant"], row["transcript"])]
            ).update(
                hgvsp=row["hgvsp"],
                polyphen=row["polyphen"],
                sift=row["sift"],
                impact=row["impact"],
            )
            if updated != 1:
                return False, ImportMessage(
                    ImportCode.UNEXPECTED_UPDATE_COUNT,
                    f"error, updated {updated} DB rows for variant {row['variant']} "
                    f"/ transcript {row['transcript']} from line {self._row_num}",
                )
            return True, updated
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPDATE_FAILED,
                f"error updating {self.object_name} object for variant "
                f"{row['variant']} / transcript {row['transcript']} "
                f"from line {self._row_num}: {e}",
            )

    def update_or_create(self, row):
        """Use foo.objects.update_or_create() to update or create the entry for
        the supplied row in DB.
        Return True, (obj, created) on success or False, ImportMessage on failure"""
        # int(float(foo)) to convert possible scientific notation to int.
        try:
            obj, created = self.upsert(
                variant_transcript_id=self.vts[(row["variant"], row["transcript"])],
                defaults={
                    "hgvsp": row["hgvsp"],
                    "polyphen": row["polyphen"],
                    "sift": row["sift"],
                    "impact": row["impact"],
                },
            )
            return True, (obj, created)
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPSERT_FAILED,
                f"error creating/updating {self.object_name} for variant "
                f"{row['variant']} / transcript {row['transcript']} from "
                f"line {self._row_num}: {e}",
            )


class ConsequenceImporter(Importer):
    """Importer class to locate the Variant Consequence data
    file and load Consequences from it"""

    model = bvlmodels.VariantConsequence
    path_component = "variants_consequences"

    def populate_caches(self):
        self.noexisting = self.model.objects.count() == 0
        self.current_chromosome = None
        self.cached_position = 0
        self.existing = {}
        self.vts = {}
        self.severities = {
            str(obj["severity_number"]): obj["pk"]
            for obj in bvlmodels.Severity.objects.values("pk", "severity_number")
        }

    def cache_chromosome(self, chromosome, position):
        if self.show_cache_messages:
            sys.stderr.write(
                f"Caching chromosome {chromosome} from positions: {position} to {position + self.dedupe_cache_window}\n"
            )
        if not self.noexisting:
            q = Q(
                variant_transcript__variant__variant_id__startswith=f"{chromosome}{self.delimiter}"
            )
            qs = self.model.objects.filter(q).values(
                "variant_transcript__variant__variant_id",
                "variant_transcript__transcript__transcript_id",
                "severity__severity_number",
                "pk",
            )
            self.existing = {
                (
                    obj["variant_transcript__variant__variant_id"],
                    obj["variant_transcript__transcript__transcript_id"],
                    str(obj["severity__severity_number"]),
                ): (obj["pk"])
                for obj in qs
            }

        q = Q(variant__variant_id__startswith=f"{chromosome}{self.delimiter}")
        qs = (
            bvlmodels.VariantTranscript.objects.annotate(
                first=StrIndex("variant__variant_id", V(self.delimiter)) + 1,
                length=StrIndex(
                    Substr("variant__variant_id", F("first")), V(self.delimiter)
                )
                - 1,
                pos=Cast(
                    Substr("variant__variant_id", F("first"), F("length")),
                    IntegerField(),
                ),
            )
            .filter(q, pos__gte=position, pos__lte=position + self.dedupe_cache_window)
            .values("pk", "variant__variant_id", "transcript__transcript_id")
        )

        self.vts = {
            (obj["variant__variant_id"], obj["transcript__transcript_id"]): obj["pk"]
            for obj in qs
        }
        self.current_chromosome = chromosome
        self.cached_position = position

    def check_existing(self, row):
        """Return true if row represents an object that already exists in
        the database (i.e. if update rather than create is needed)"""
        if self.noexisting:
            return False
        return (row["variant"], row["transcript"], row["severity"]) in self.existing

    def clean_data(self, row):
        """Clean the input data in row & return cleaned row"""
        row["severity"] = str(row["severity"])
        chromosome, position, _ = row["variant"].split(self.delimiter, 2)
        position = int(position)
        if (
            self.current_chromosome != chromosome
            or position is None
            or position > self.cached_position + self.dedupe_cache_window
        ):
            self.cache_chromosome(chromosome, position)
        errors = []
        if row["variant"] == "":
            errors.append(f"no variant specified")

        if row["transcript"] in ("", "NA", "."):
            row["transcript"] = None
        if errors:
            return False, errors
        if (row["variant"], row.get("transcript")) not in self.vts:
            return (
                False,
                [
                    "variant transcript object not found for consequence of variant "
                    f"{row['variant']} transcript {row['transcript']}"
                ],
            )
        return True, row

    def created_row_object(self, row):
        """Create a new object to represent the row supplied.
        Return True, object on success or False, ImportMessage on failure"""
        vt = self.vts.get((row["variant"], row["transcript"]), None)
        if vt is None:
            return False, ImportMessage(
                ImportCode.VARIANT_TRANSCRIPT_NOT_FOUND,
                "variant transcript object not found for consequence of "
                f"variant {row['variant']} transcript {row['transcript']}",
            )
        severity = self.severities.get(
            row["severity"], self.severities.get(str(row["severity"]), None)
        )
        if severity is None:
            return False, ImportMessage(
                ImportCode.SEVERITY_NOT_FOUND,
                f"severity object with number {row['severity']} not found for "
                f"consequence of variant {row['variant']} "
                f"transcript {row['transcript']}",
            )
        try:
            return True, self.model(
                variant_transcript_id=vt,
                severity_id=severity,
            )
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_CREATE_FAILED,
                f"error creating object for bulk create of {self.object_name} for "
                f"variant {row['variant']} / transcript {row['transcript']} from "
                f"line {self._row_num}: {e}",
            )

    def update(self, row):
        """Update the existing object in the DB for the supplied row.
        Return True, 1 on success or False, ImportMessage on failure"""
        # This is significantly *faster* than doing bulk updates
        try:
            updated = self.model.objects.filter(
                variant_transcript_id=self.vts[(row["variant"], row["transcript"])],
                severity_id=self.severities[row["severity"]],
            ).update(
                severity_id=self.severities[row["severity"]],
            )
            if updated < 1:
                # variant-transcript pairs can have multiple consequences
                return False, ImportMessage(
                    ImportCode.UNEXPECTED_UPDATE_COUNT,
                    f"error, updated {updated} DB rows for variant {row['variant']} "
                    f"/ transcript {row['transcript']} from line {self._row_num}",
                )
            return True, updated
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPDATE_FAILED,
                f"error updating {self.object_name} object for variant "
                f"{row['variant']} / transcript {row['transcript']} from "
                f"line {self._row_num}: {e}",
            )

    def update_or_create(self, row):
        """Use foo.objects.update_or_create() to update or create the entry for
        the supplied row in DB.
        Return True, (obj, created) on success or False, ImportMessage on failure"""
        # int(float(foo)) to convert possible scientific notation to int.
        try:
            obj, created = self.upsert(
                variant_transcript_id=self.vts[(row["variant"], row["transcript"])],
                severity_id=self.severities[row["severity"]],
            )
            return True, (obj, created)
        except Exception as e:
            return False, ImportMessage(
                ImportCode.OBJECT_UPSERT_FAILED,
                f"error creating/updating {self.object_name} for variant "
                f"{row['variant']} / transcript {row['transcript']} from "
                f"line {self._row_num}: {e}",
            )
