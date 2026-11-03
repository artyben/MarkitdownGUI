"""The requirements this software is built to satisfy, and what verifies each one.

This registry is the single source for the traceability matrix. Each requirement names the
modules that implement it and the tests that verify it.

``tools/generate_traceability.py`` checks every test named here against the collected suite. A
renamed or deleted test therefore fails traceability generation rather than leaving the matrix
quietly wrong.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Requirement:
    """One requirement and the evidence for it."""

    #: Stable identifier, cited from other documents.
    id: str
    #: What the software must do.
    statement: str
    #: How the requirement is met.
    mechanism: str
    #: Modules implementing the mechanism, relative to the repository root.
    implemented_by: tuple[str, ...]
    #: Test functions verifying the requirement, as ``module::function``.
    verified_by: tuple[str, ...] = ()
    #: Evidence that is not a test, for requirements a test cannot reach.
    other_evidence: str = ""


@dataclass(frozen=True)
class RequirementGroup:
    """A related set of requirements."""

    title: str
    summary: str
    requirements: list[Requirement] = field(default_factory=list)


A1 = "tests/test_compliance_a1_network.py"
A2 = "tests/test_compliance_a2_retention.py"
A3 = "tests/test_compliance_a3_logging.py"
CONV = "tests/test_conversion.py"
EST = "tests/test_estimate_and_merge.py"
IMG = "tests/test_image_export.py"
GUI = "tests/test_gui.py"
SHAPE = "tests/test_output_shaping.py"
STRESS = "tests/test_stress.py"
ADV = "tests/test_advisor.py"
COMPLETE = "tests/test_completeness_and_calibration.py"
HEADLESS = "tests/test_headless.py"
LIC = "tests/test_licences.py"


OPERATING_CONSTRAINTS = RequirementGroup(
    title="Operating constraints",
    summary=(
        "Conditions the software must satisfy in order to be deployable in a restricted "
        "environment. These were fixed before implementation began and have not changed."
    ),
    requirements=[
        Requirement(
            id="A1.1",
            statement="No network-capable converter is available to process a document.",
            mechanism=(
                "The application never invokes the converter library's default registration. "
                "It registers fourteen named offline converters explicitly. A test asserts the "
                "registered set equals the allow-list, and a further test fails if the library "
                "gains a converter that has not been assessed."
            ),
            implemented_by=("src/markitdown_gui/engine/registry.py",),
            verified_by=(
                f"{A1}::test_registry_contains_only_offline_converters",
                f"{A1}::test_excluded_converter_is_not_registered",
                f"{A1}::test_upstream_has_not_added_an_unreviewed_converter",
            ),
        ),
        Requirement(
            id="A1.2",
            statement=(
                "Code capable of transmitting a document is absent from the installed application."
            ),
            mechanism=(
                "The packaging specification excludes the network-capable converter modules and "
                "the cloud client libraries. A runtime hook substitutes stub modules so the "
                "library still imports; constructing a stub raises."
            ),
            implemented_by=(
                "packaging/markitdown_gui.spec",
                "packaging/rthook_block_converters.py",
            ),
            other_evidence=(
                "Verified against the installed application by "
                "`MarkItDownGUI.exe --self-check`, which asserts each module is a stub, that "
                "constructing it is refused, and that each cloud client library cannot be "
                "imported. Also confirmed by inspecting the installation directory."
            ),
        ),
        Requirement(
            id="A1.3",
            statement="No outbound network connection can be established by any component.",
            mechanism=(
                "A guard installed before any converter exists replaces the connection and "
                "name-resolution entry points of the socket module. Connections to any "
                "non-loopback address, and resolution of any non-loopback name, raise. Loopback "
                "is permitted because the standard library implements socketpair on it; a "
                "loopback connection cannot carry data off the device."
            ),
            implemented_by=("src/markitdown_gui/engine/egress_guard.py",),
            verified_by=(
                f"{A1}::test_guard_is_installed",
                f"{A1}::test_dns_resolution_is_blocked",
                f"{A1}::test_gethostbyname_is_blocked",
                f"{A1}::test_create_connection_is_blocked",
                f"{A1}::test_raw_socket_connect_to_public_ip_is_blocked",
                f"{A1}::test_udp_sendto_is_blocked",
                f"{A1}::test_requests_library_is_blocked",
                f"{A1}::test_urllib_is_blocked",
                f"{A1}::test_loopback_is_permitted",
            ),
        ),
        Requirement(
            id="A1.4",
            statement="No resource is downloaded at runtime.",
            mechanism=(
                "The recognition libraries would otherwise fetch their models on first use. All "
                "four models are acquired at build time, recorded with their SHA-256 digests, "
                "and loaded from paths inside the installation. A missing model raises rather "
                "than falling back to a download."
            ),
            implemented_by=(
                "src/markitdown_gui/engine/ocr/engine.py",
                "src/markitdown_gui/engine/ocr/tables.py",
                "tools/fetch_models.py",
            ),
            verified_by=(
                f"{A1}::test_all_ocr_models_are_present_locally",
                f"{A1}::test_table_model_is_present_locally",
                f"{A1}::test_ocr_engine_constructs_without_network",
                f"{A1}::test_table_recogniser_constructs_without_network",
            ),
        ),
        Requirement(
            id="A1.5",
            statement="The application launches no other program.",
            mechanism=(
                "A launched program would sit outside every other control here, with its own "
                "network access, logging and write locations, so none is started. The only "
                "process launch the product had, opening the output folder in File Explorer, "
                "was replaced by copying the folder's path. A lint rule bans the "
                "process-launching APIs throughout the project, with one declared exception "
                "for build-time tooling that is not shipped. A dependency is held to the same "
                "standard: MarkItDown can pipe document bytes into ExifTool found through the "
                "environment, and a test plants one to prove it is never reached."
            ),
            implemented_by=(
                "src/markitdown_gui/gui/app.py",
                "src/markitdown_gui/engine/registry.py",
                "pyproject.toml",
            ),
            verified_by=(
                f"{A1}::test_nothing_the_application_does_launches_another_program",
                f"{A1}::test_the_launch_detector_catches_the_route_it_guards",
            ),
            other_evidence=(
                "Enforced statically by ruff rule TID251, a build gate, which rejects "
                "subprocess, os.system, os.popen, os.startfile, os.exec*, os.spawn*, "
                "os.posix_spawn, the asyncio subprocess functions and the process-starting "
                "parts of multiprocessing and concurrent.futures everywhere except "
                "tools/external_programs.py."
            ),
        ),
        Requirement(
            id="A2.1",
            statement="Source documents are never modified.",
            mechanism=(
                "Input files are opened read-only. No write handle is obtained on an input file "
                "at any point."
            ),
            implemented_by=("src/markitdown_gui/engine/converter.py",),
            verified_by=(f"{A2}::test_conversion_does_not_modify_source_files",),
        ),
        Requirement(
            id="A2.2",
            statement="Nothing is written outside the output folder the user selects.",
            mechanism=(
                "Converted Markdown and any exported images are written only beneath the "
                "selected folder. Image export is confined to one module, so the set of "
                "locations that can receive document content is established by reading one file."
            ),
            implemented_by=(
                "src/markitdown_gui/engine/converter.py",
                "src/markitdown_gui/engine/images.py",
            ),
            verified_by=(
                f"{A2}::test_conversion_creates_no_files_outside_the_output_folder",
                f"{A2}::test_output_written_only_to_chosen_folder",
                f"{IMG}::test_no_image_is_written_outside_the_output_folder",
                f"{A2}::test_collision_rename_does_not_destroy_existing_output",
                f"{A2}::test_collision_skip_leaves_original_untouched",
            ),
        ),
        Requirement(
            id="A2.3",
            statement="Temporary working files never outlive the conversion that created them.",
            mechanism=(
                "One directory per run, beneath the user's own temporary directory, removed in a "
                "finally block so teardown occurs on success, on handled error and on unhandled "
                "exception alike. A shutdown hook removes any directory still open, and a "
                "startup sweep removes directories left by a process that was killed."
            ),
            implemented_by=("src/markitdown_gui/engine/tempspace.py",),
            verified_by=(
                f"{A2}::test_run_space_is_removed_on_success",
                f"{A2}::test_run_space_is_removed_on_exception",
                f"{A2}::test_run_space_removes_nested_content",
                f"{A2}::test_run_spaces_are_isolated_from_each_other",
                f"{A2}::test_orphan_sweep_removes_only_our_own_stale_directories",
            ),
        ),
        Requirement(
            id="A2.4",
            statement="No record of which documents were converted is retained.",
            mechanism=(
                "The settings file holds preferences and the chosen output folder only. There is "
                "no recent-files list, no input path and no cached content. A test asserts the "
                "settings structure contains no field capable of holding input-file identity."
            ),
            implemented_by=("src/markitdown_gui/gui/settings.py",),
            verified_by=(f"{A2}::test_settings_contain_no_input_file_identity",),
        ),
        Requirement(
            id="A3.1",
            statement="Diagnostics are disabled unless the user enables them.",
            mechanism=(
                "Logging is routed to a null handler by default. No file is created anywhere "
                "until configure_logging is called with logging enabled."
            ),
            implemented_by=("src/markitdown_gui/engine/safelog.py",),
            verified_by=(f"{A3}::test_logging_is_disabled_by_default",),
        ),
        Requirement(
            id="A3.2",
            statement=(
                "No file name, path or document content is written to a log, at any level, "
                "whether or not diagnostics are enabled."
            ),
            mechanism=(
                "Two independent layers. A filter rewrites the message and its arguments before "
                "any handler formats them; a formatter redacts the fully formatted record, which "
                "is the only layer able to reach an exception traceback. Redaction combines "
                "pattern matching against path-shaped text with an explicitly registered set of "
                "the values in play. Handlers are attached to the root logger, so third-party "
                "libraries are subject to the same policy. The document-parsing libraries are "
                "additionally capped at INFO, because at DEBUG they log the bytes they are "
                "reading, which is document content that redaction cannot recognise as "
                "sensitive."
            ),
            implemented_by=("src/markitdown_gui/engine/safelog.py",),
            verified_by=(
                f"{A3}::test_no_filename_or_content_reaches_the_log_under_full_verbosity",
                f"{A3}::test_document_parsers_cannot_be_turned_up_to_log_the_document",
                f"{A3}::test_path_like_text_is_redacted",
                f"{A3}::test_registered_values_are_redacted_even_when_not_path_shaped",
                f"{A3}::test_longest_match_wins",
                f"{A3}::test_ordinary_prose_is_left_alone",
                f"{A3}::test_exception_tracebacks_are_redacted",
                f"{A3}::test_third_party_loggers_are_captured",
                f"{IMG}::test_exported_image_paths_are_never_logged",
                f"{CONV}::test_errors_do_not_leak_paths_in_str",
            ),
        ),
        Requirement(
            id="A4.1",
            statement="The application installs and runs without administrator rights.",
            mechanism=(
                "The installer requests the lowest privileges and installs into the user's own "
                "profile. It registers no service, driver, scheduled task, shell extension or "
                "file association, modifies no system path, and writes to the current user's "
                "registry hive only."
            ),
            implemented_by=("packaging/installer.iss",),
            other_evidence=(
                "Verified by installing, inspecting, uninstalling and reinstalling on a target "
                "machine. No elevation prompt appears; the registry footprint is a single "
                "uninstall entry under the current user, with no machine-wide entries. Recorded "
                "in `compliance/COMPLIANCE_PACK.md`."
            ),
        ),
    ],
)


CONVERSION = RequirementGroup(
    title="Conversion",
    summary="What the software converts, and what the output contains.",
    requirements=[
        Requirement(
            id="F1.1",
            statement="Documents in the supported formats convert to Markdown.",
            mechanism=(
                "Each format is handled by its own converter. Structured content is preserved "
                "where the format carries it: spreadsheet sheets become tables, and a "
                "presentation chart becomes a table of its underlying values."
            ),
            implemented_by=("src/markitdown_gui/engine/converter.py",),
            verified_by=(
                f"{CONV}::test_text_layer_pdf_converts_without_ocr",
                f"{CONV}::test_csv_converts",
                f"{CONV}::test_json_converts",
                f"{CONV}::test_html_converts_to_markdown",
                f"{CONV}::test_xlsx_includes_all_sheets",
                f"{CONV}::test_pptx_chart_becomes_a_markdown_table",
                f"{STRESS}::test_wide_workbook_includes_every_sheet",
                f"{STRESS}::test_large_pdf_converts_completely",
            ),
        ),
        Requirement(
            id="F1.2",
            statement="Every failure is reported in terms the user can act on.",
            mechanism=(
                "Each failure mode raises a distinct typed error carrying a message for display. "
                "An encrypted document is identified as password-protected rather than as "
                "damaged, which requires inspecting the file directly because the underlying "
                "library reports encryption with an empty message."
            ),
            implemented_by=(
                "src/markitdown_gui/engine/errors.py",
                "src/markitdown_gui/engine/converter.py",
            ),
            verified_by=(
                f"{CONV}::test_corrupt_pdf_raises_typed_error",
                f"{CONV}::test_empty_file_raises_typed_error",
                f"{CONV}::test_audio_is_reported_as_unsupported",
                f"{CONV}::test_missing_file_raises_typed_error",
                f"{CONV}::test_scanned_pdf_without_ocr_reports_no_text_layer",
                f"{STRESS}::test_password_protected_pdf_is_identified_as_such",
                f"{STRESS}::test_password_protected_pdf_with_ocr_also_identified",
                f"{STRESS}::test_unencrypted_pdf_is_not_misreported_as_encrypted",
            ),
        ),
        Requirement(
            id="F1.3",
            statement="Content a conversion could not recover is counted and reported.",
            mechanism=(
                "A page whose content is an image yields its running header and nothing else "
                "when recognition is off, and the output still reads as complete. Such pages "
                "are counted during assembly and the count is surfaced as a note on the "
                "result, in the interface, in the front matter and in the headless report. "
                "Where recognition was off the note names it as the remedy. A page that is "
                "itself a table is exempt, because it carries no prose and is not a loss."
            ),
            implemented_by=(
                "src/markitdown_gui/engine/completeness.py",
                "src/markitdown_gui/engine/converter.py",
            ),
            verified_by=(
                f"{COMPLETE}::test_a_scanned_page_among_typeset_ones_is_counted",
                f"{COMPLETE}::test_the_loss_is_named_in_the_result_notes",
                f"{COMPLETE}::test_recognition_recovers_the_page_and_the_count_falls",
                f"{COMPLETE}::test_the_loss_reaches_the_front_matter",
                f"{COMPLETE}::test_a_running_header_is_not_substantive",
                f"{COMPLETE}::test_a_text_document_reports_no_empty_pages",
                f"{COMPLETE}::test_an_occasional_blank_page_is_not_reported",
                f"{HEADLESS}::test_content_loss_is_reported",
            ),
        ),
        Requirement(
            id="F2.1",
            statement="Scanned documents, which carry no text, are converted to readable text.",
            mechanism=(
                "Coverage analysis decides per page whether a usable text layer exists. Pages "
                "without one are recognised in full. Force mode recognises every page regardless, "
                "for documents whose text layer is present but unusable."
            ),
            implemented_by=(
                "src/markitdown_gui/engine/coverage.py",
                "src/markitdown_gui/engine/ocr/engine.py",
            ),
            verified_by=(
                f"{CONV}::test_scanned_pdf_recovered_by_ocr",
                f"{CONV}::test_force_mode_ocrs_a_page_that_has_a_text_layer",
            ),
        ),
        Requirement(
            id="F2.2",
            statement="Recognition never degrades what extraction already produced.",
            mechanism=(
                "Where a page has a usable text layer, recognition is confined to the image "
                "regions on that page, so nothing overlaps. Where both cover the same region, a "
                "similarity check discards recognised lines already present in the extracted "
                "text. Recognised content is delimited and labelled by default, so its "
                "provenance is visible."
            ),
            implemented_by=("src/markitdown_gui/engine/ocr/merge.py",),
            verified_by=(
                f"{CONV}::test_ocr_is_additive_and_does_not_lose_extracted_text",
                f"{CONV}::test_ocr_marking_can_be_disabled",
                f"{EST}::test_duplicate_suppression_removes_text_already_extracted",
                f"{EST}::test_duplicate_suppression_keeps_short_fragments",
                f"{EST}::test_lines_are_grouped_into_visual_rows",
                f"{EST}::test_marked_block_is_delimited_and_labelled",
                f"{EST}::test_unmarked_block_is_bare",
            ),
        ),
        Requirement(
            id="F2.3",
            statement="A table that exists only as an image becomes a Markdown table.",
            mechanism=(
                "A table-structure model recovers the grid from an image. A result is accepted "
                "as a table only when a sufficient proportion of its cells contain text, "
                "because the model imposes a grid on any image containing rectangular shapes "
                "and would otherwise report a diagram as a sparse table. Table recovery runs on "
                "a page's regions whatever the recognition mode: whole-page recognition returns "
                "a table's contents as loose text, losing the column structure, so in force "
                "mode the region pass still runs and the page pass is suppressed over the "
                "table's area."
            ),
            implemented_by=("src/markitdown_gui/engine/ocr/tables.py",),
            verified_by=(
                f"{CONV}::test_image_of_table_becomes_a_markdown_table",
                f"{CONV}::test_auto_mode_recovers_the_same_table",
                f"{CONV}::test_force_mode_still_recovers_a_table",
                f"{CONV}::test_force_mode_does_not_repeat_the_table_as_loose_text",
                f"{EST}::test_html_table_converts_to_markdown",
                f"{EST}::test_sparse_grid_is_rejected_as_a_table",
                f"{EST}::test_table_block_is_not_blockquoted",
                f"{EST}::test_pipes_in_cells_are_escaped",
            ),
        ),
        Requirement(
            id="F2.4",
            statement=(
                "A table ruled in a PDF's own content is converted to a Markdown table, and the "
                "result does not depend on any other setting."
            ),
            mechanism=(
                "Every PDF page is read by one route, whatever the recognition and image "
                "settings. Ruled tables are located and converted, and emitted in reading order "
                "with the prose around them. Only ruled tables are detected: detection by "
                "column alignment was measured against real technical manuals and rejected, "
                "because it shreds prose into columns and splits words across cells. Text given "
                "a false structure is worse than text with none, because the loss is invisible. "
                "A detected region that does not convert is emitted as ordinary text, so a "
                "false detection costs nothing."
            ),
            implemented_by=(
                "src/markitdown_gui/engine/pagetext.py",
                "src/markitdown_gui/engine/ocr/tables.py",
                "src/markitdown_gui/engine/converter.py",
            ),
            verified_by=(
                f"{CONV}::test_a_ruled_table_becomes_a_markdown_table",
                f"{CONV}::test_text_around_a_table_keeps_its_reading_order",
                f"{CONV}::test_table_output_does_not_depend_on_the_recognition_setting",
                f"{CONV}::test_table_output_does_not_depend_on_the_image_setting",
                f"{CONV}::test_a_blank_form_is_not_a_table",
                f"{CONV}::test_prose_only_pages_produce_no_tables",
            ),
        ),
        Requirement(
            id="F3.1",
            statement="Document figures can be exported as image files alongside the Markdown.",
            mechanism=(
                "Embedded images are written with their original bytes and format; figure "
                "regions in PDFs are cropped from the rendered page. Each is referenced from the "
                "Markdown by a relative path, so the document and its figures work as a pair "
                "wherever they are moved. Identical images are written once."
            ),
            implemented_by=("src/markitdown_gui/engine/images.py",),
            verified_by=(
                f"{IMG}::test_pptx_embedded_image_is_exported_and_referenced",
                f"{IMG}::test_pdf_figures_are_exported",
                f"{IMG}::test_standalone_image_is_exported",
                f"{IMG}::test_reference_resolves_relative_to_the_markdown",
                f"{IMG}::test_original_bytes_and_format_are_preserved",
                f"{IMG}::test_extension_follows_the_bytes_not_the_declared_type",
                f"{IMG}::test_identical_images_are_written_once",
                f"{IMG}::test_export_works_with_ocr_disabled",
                f"{IMG}::test_scanned_page_export_does_not_duplicate_its_own_figure",
            ),
        ),
        Requirement(
            id="F3.4",
            statement="A figure found by more than one detector is exported once.",
            mechanism=(
                "A figure drawn partly as a raster image and partly as vector rules is detected "
                "twice, the vector bound usually enclosing the raster one together with the "
                "caption. Regions are planned before use: where two overlap substantially the "
                "larger is kept. Content hashing cannot detect this, because the two crops "
                "differ."
            ),
            implemented_by=("src/markitdown_gui/engine/coverage.py",),
            verified_by=(
                f"{EST}::test_a_figure_found_twice_is_exported_once",
                f"{EST}::test_two_adjacent_figures_both_survive",
                f"{EST}::test_slightly_overlapping_figures_both_survive",
                f"{EST}::test_regions_are_numbered_within_their_kind",
                f"{EST}::test_numbering_is_contiguous_after_a_duplicate_is_removed",
                f"{EST}::test_an_image_region_is_preferred_over_an_identical_diagram_region",
                f"{EST}::test_planning_without_diagrams_returns_the_image_regions_unchanged",
                f"{EST}::test_degenerate_boxes_do_not_swallow_real_regions",
            ),
        ),
        Requirement(
            id="F3.2",
            statement=("An image name inside a document cannot influence where a file is written."),
            mechanism=(
                "Output filenames are generated from the page and figure index. The generated "
                "part carries the identity and owes nothing to the document's content. A "
                "caption read from the figure may be appended to make the name meaningful, but "
                "it is reduced to lowercase letters and digits first and can only ever be a "
                "suffix, so a crafted caption cannot change where a file is written. The "
                "sidecar folder name does derive from the source filename and is sanitised to "
                "a single path component."
            ),
            implemented_by=("src/markitdown_gui/engine/images.py",),
            verified_by=(
                f"{IMG}::test_sidecar_name_cannot_escape_the_output_folder",
                f"{IMG}::test_malicious_image_name_cannot_escape",
                f"{IMG}::test_docx_with_traversal_image_part_stays_contained",
                f"{IMG}::test_a_crafted_caption_cannot_escape_the_folder",
                f"{IMG}::test_a_caption_never_replaces_the_generated_name",
                f"{IMG}::test_a_caption_makes_the_filename_meaningful",
                f"{IMG}::test_an_unusable_caption_leaves_the_generated_name_alone",
                f"{IMG}::test_a_long_caption_is_truncated",
                f"{IMG}::test_a_caption_is_found_on_a_figure",
                f"{IMG}::test_text_without_a_caption_yields_none",
            ),
        ),
        Requirement(
            id="F3.3",
            statement="Export produces no clutter when a document has no figures.",
            mechanism=(
                "The sidecar folder is created on first write and removed if nothing was written "
                "into it. Undersized and near-uniform images are filtered out."
            ),
            implemented_by=("src/markitdown_gui/engine/images.py",),
            verified_by=(
                f"{IMG}::test_no_sidecar_folder_for_a_document_without_images",
                f"{IMG}::test_no_folder_is_created_when_nothing_is_exported",
                f"{IMG}::test_folder_is_created_only_on_first_write",
                f"{IMG}::test_tiny_images_are_rejected",
                f"{IMG}::test_uniform_images_are_rejected",
                f"{IMG}::test_varied_images_are_accepted",
                f"{IMG}::test_placeholder_mode_writes_nothing",
                f"{CONV}::test_data_uris_are_stripped_by_default",
                f"{CONV}::test_inline_mode_retains_payloads",
            ),
        ),
    ],
)


INGESTION = RequirementGroup(
    title="Preparing output for a retrieval system",
    summary=(
        "A converted document is one file, which suits a reader. The system it is destined for "
        "may accept only a few files at a time, may not read a folder, and divides what it is "
        "given by position rather than by section. These settings shape the same conversion to "
        "suit it. Each is off by default, so output is unchanged unless asked for."
    ),
    requirements=[
        Requirement(
            id="F6.1",
            statement="A passage can be traced back to the page it came from.",
            mechanism=(
                "Each page is marked with a comment giving its number. An HTML comment is "
                "invisible wherever the Markdown is rendered but present in the text a "
                "retrieval system indexes, and adds no words to the document."
            ),
            implemented_by=("src/markitdown_gui/engine/ocr/merge.py",),
            verified_by=(
                f"{SHAPE}::test_page_anchors_are_added_when_asked",
                f"{SHAPE}::test_page_anchors_are_absent_by_default",
                f"{SHAPE}::test_page_anchors_add_no_words",
            ),
        ),
        Requirement(
            id="F6.2",
            statement=(
                "A document's own section numbering can be used to give it heading structure."
            ),
            mechanism=(
                "PDF records no headings, so converted PDFs are flat and a retrieval system "
                "divides them by position. Technical documents number their sections in the "
                "body text, and that numbering survives conversion, so numbered lines can be "
                "promoted to headings at a depth matching the numbering. This adds heading "
                "markers and no words, which a test holds to account. It is nonetheless "
                "inference, so it is off by default."
            ),
            implemented_by=("src/markitdown_gui/engine/headings.py",),
            verified_by=(
                f"{SHAPE}::test_numbered_sections_become_headings",
                f"{SHAPE}::test_heading_depth_follows_the_numbering",
                f"{SHAPE}::test_a_measurement_is_not_a_heading",
                f"{SHAPE}::test_a_single_number_is_not_a_heading",
                f"{SHAPE}::test_a_long_numbered_line_is_not_a_heading",
                f"{SHAPE}::test_table_rows_and_quotes_are_left_alone",
                f"{SHAPE}::test_inferring_headings_adds_no_words",
            ),
        ),
        Requirement(
            id="F6.3",
            statement="A converted document can carry its own provenance.",
            mechanism=(
                "The document opens with a block recording the source filename, page count and "
                "the settings it was converted under, so that a passage lifted out of it "
                "arrives with the context a reader needs to judge it."
            ),
            implemented_by=("src/markitdown_gui/engine/converter.py",),
            verified_by=(
                f"{SHAPE}::test_front_matter_records_the_source_and_settings",
                f"{SHAPE}::test_front_matter_is_absent_by_default",
            ),
        ),
        Requirement(
            id="F6.4",
            statement=(
                "A long document can be divided, and several short ones combined, to suit an "
                "upload limit."
            ),
            mechanism=(
                "Division is at page boundaries, using the page markers, and writes an index "
                "listing the parts. Combination places each document under a heading naming "
                "its source, so a passage can still be attributed. Nothing is discarded by "
                "either operation."
            ),
            implemented_by=("src/markitdown_gui/engine/assembly.py",),
            verified_by=(
                f"{SHAPE}::test_splitting_divides_at_page_boundaries",
                f"{SHAPE}::test_splitting_loses_no_content",
                f"{SHAPE}::test_a_document_without_anchors_is_not_split",
                f"{SHAPE}::test_written_parts_carry_an_index",
                f"{SHAPE}::test_split_parts_are_written_only_inside_the_output_folder",
                f"{SHAPE}::test_merging_keeps_every_document_under_its_own_heading",
                f"{SHAPE}::test_merging_nothing_yields_nothing",
            ),
        ),
        Requirement(
            id="F6.5",
            statement="Every ingestion setting is reachable, persistent and locked during a run.",
            mechanism=(
                "Each is a control in the interface, saved with the other preferences and "
                "registered with the state machine that locks the interface while a conversion "
                "runs."
            ),
            implemented_by=(
                "src/markitdown_gui/gui/controls.py",
                "src/markitdown_gui/gui/settings.py",
                "src/markitdown_gui/gui/worker.py",
            ),
            verified_by=(
                f"{GUI}::test_ingestion_options_are_persisted",
                f"{GUI}::test_ingestion_options_reach_the_engine",
                f"{GUI}::test_ingestion_options_lock_during_conversion",
            ),
        ),
    ],
)


INTERFACE = RequirementGroup(
    title="Interface",
    summary="How the application behaves while a user operates it.",
    requirements=[
        Requirement(
            id="F4.1",
            statement="The user is told what will happen before committing to a conversion.",
            mechanism=(
                "A selected folder is scanned and every file listed, including those that will "
                "not be converted, each with its reason. An estimated duration is shown and "
                "recalculated whenever an option changes. PDFs are sampled to predict how much "
                "of the work requires recognition."
            ),
            implemented_by=(
                "src/markitdown_gui/engine/estimate.py",
                "src/markitdown_gui/gui/queue_panel.py",
            ),
            verified_by=(
                f"{GUI}::test_scanning_lists_convertible_and_skipped_files",
                f"{EST}::test_scan_separates_convertible_from_skipped",
                f"{EST}::test_scan_gives_a_reason_for_every_skipped_file",
                f"{EST}::test_scan_deduplicates",
                f"{EST}::test_scan_non_recursive_ignores_subfolders",
                f"{EST}::test_ocr_estimate_exceeds_non_ocr_estimate",
                f"{EST}::test_scanned_pdf_is_predicted_to_need_ocr",
                f"{EST}::test_scanned_page_is_not_double_counted_as_a_figure",
                f"{EST}::test_force_mode_ocrs_every_page",
                f"{EST}::test_estimate_never_negative_or_nan",
                f"{EST}::test_duration_phrasing",
                f"{EST}::test_duration_never_reads_zero",
            ),
        ),
        Requirement(
            id="F4.2",
            statement="The interface cannot be changed while a conversion is running.",
            mechanism=(
                "A state machine owns the locked state and applies it to every registered "
                "control at once, rather than each control being enabled and disabled at its own "
                "call site."
            ),
            implemented_by=("src/markitdown_gui/gui/state.py",),
            verified_by=(f"{GUI}::test_conversion_locks_the_interface_then_releases_it",),
        ),
        Requirement(
            id="F4.3",
            statement="Progress is reported, and a conversion can be stopped without losing work.",
            mechanism=(
                "Each file is converted and written independently, in queue order. Cancellation "
                "therefore discards only the file in progress and those not yet started. Progress "
                "is reported per page where the format has pages, and for the batch as a whole."
            ),
            implemented_by=(
                "src/markitdown_gui/gui/worker.py",
                "src/markitdown_gui/gui/progress.py",
            ),
            verified_by=(
                f"{GUI}::test_cancelling_keeps_already_converted_files",
                f"{GUI}::test_batch_bar_appears_only_for_multiple_files",
                f"{CONV}::test_progress_callback_reports_pages",
                f"{CONV}::test_cancellation_raises_promptly",
                f"{STRESS}::test_large_pdf_reports_monotonic_progress",
                f"{STRESS}::test_large_pdf_can_be_cancelled_promptly",
            ),
        ),
        Requirement(
            id="F4.4",
            statement="One unconvertible file does not stop a batch.",
            mechanism=(
                "Each file is converted in isolation. A failure is recorded against that file and "
                "the batch continues. The converter remains usable afterwards."
            ),
            implemented_by=("src/markitdown_gui/gui/worker.py",),
            verified_by=(
                f"{GUI}::test_conversion_reports_failures_without_stopping_the_batch",
                f"{STRESS}::test_one_bad_file_does_not_stop_a_batch",
                f"{STRESS}::test_converter_is_reusable_after_a_failure",
            ),
        ),
        Requirement(
            id="F4.5",
            statement="Selected options are retained between sessions.",
            mechanism=(
                "Options are written to a settings file when changed, and sub-options are enabled "
                "only when the option they depend on is selected, so the interface always "
                "reflects what a conversion would do."
            ),
            implemented_by=(
                "src/markitdown_gui/gui/settings.py",
                "src/markitdown_gui/gui/controls.py",
            ),
            verified_by=(
                f"{GUI}::test_options_are_persisted",
                f"{GUI}::test_recognition_sub_options_follow_the_parent_option",
                f"{GUI}::test_export_sub_options_follow_the_image_mode",
                f"{GUI}::test_clearing_empties_the_queue",
                f"{GUI}::test_preview_shows_the_converted_content",
            ),
        ),
        Requirement(
            id="F4.6",
            statement="The user can reach the output folder without the application starting "
            "another program.",
            mechanism=(
                "The button beneath the preview copies the output folder's path to the "
                "clipboard, using Tk's own clipboard, and confirms it. The user pastes it into "
                "File Explorer. It is disabled when no folder is chosen or the folder no longer "
                "exists, and then leaves the clipboard untouched."
            ),
            implemented_by=(
                "src/markitdown_gui/gui/preview_panel.py",
                "src/markitdown_gui/gui/app.py",
            ),
            verified_by=(
                f"{GUI}::test_the_output_folder_path_is_copied_rather_than_opened",
                f"{GUI}::test_nothing_is_copied_when_the_output_folder_is_gone",
            ),
        ),
    ],
)


ADVICE = RequirementGroup(
    title="Advising on settings",
    summary=(
        "Which settings suit a document depends on what is inside it, which the user cannot "
        "always tell by looking. Analysis inspects a sample of the document and says what it "
        "found and what follows from it. It recommends and never applies: the settings change "
        "only when the user asks for them to."
    ),
    requirements=[
        Requirement(
            id="F7.1",
            statement="Advice is derived only from the document, and repeats none of its content.",
            mechanism=(
                "A sample of pages is examined for the signals the conversion already computes: "
                "text coverage, ruled tables offered and accepted, figures, vector diagrams and "
                "numbered sections. The findings state counts and proportions. No text read from "
                "the document appears in them, so advice may be shown and reported without "
                "carrying document content with it."
            ),
            implemented_by=("src/markitdown_gui/engine/advisor.py",),
            verified_by=(
                f"{ADV}::test_the_advice_names_no_document_content",
                f"{ADV}::test_a_scan_is_recognised_as_one",
                f"{ADV}::test_a_text_document_is_not_sent_for_recognition",
                f"{ADV}::test_a_ruled_table_is_reported",
                f"{ADV}::test_an_unnumbered_document_is_told_headings_would_do_nothing",
                f"{ADV}::test_a_sound_text_layer_scores_near_one",
                f"{ADV}::test_a_text_layer_holding_none_of_what_is_printed_scores_zero",
            ),
        ),
        Requirement(
            id="F7.2",
            statement="A recommendation is never applied unless the user asks for it.",
            mechanism=(
                "Analysis returns a value object. In the interface, Apply sets the controls and "
                "starts nothing, so the user sees what changed before converting. Headlessly the "
                "command line is obeyed as written unless ``--auto-settings`` is given, and the "
                "report then records both the advice and the settings actually used."
            ),
            implemented_by=(
                "src/markitdown_gui/engine/advisor.py",
                "src/markitdown_gui/gui/advice_panel.py",
                "src/markitdown_gui/cli.py",
            ),
            verified_by=(
                f"{ADV}::test_advice_does_not_change_the_settings_it_was_given",
                f"{HEADLESS}::test_advice_is_not_applied_without_being_asked_for",
                f"{HEADLESS}::test_auto_settings_records_both_the_advice_and_what_was_used",
            ),
        ),
        Requirement(
            id="F7.3",
            statement="Analysing a document writes nothing.",
            mechanism=(
                "Analysis reads the document and returns a value held in memory. The only file "
                "it can produce is the JSON report, and only where the user names one."
            ),
            implemented_by=("src/markitdown_gui/engine/advisor.py",),
            verified_by=(
                f"{ADV}::test_analysis_writes_nothing",
                f"{HEADLESS}::test_analysis_converts_nothing",
            ),
        ),
        Requirement(
            id="F7.4",
            statement="A document that cannot be examined does not stop the rest being examined.",
            mechanism=(
                "A failure to open a document is reported as the reason conversion would give, "
                "so the user is not told two different things about one file. A page that cannot "
                "be examined reduces the sample rather than failing the analysis."
            ),
            implemented_by=("src/markitdown_gui/engine/advisor.py",),
            verified_by=(
                f"{ADV}::test_a_damaged_document_reports_the_reason_conversion_would",
                f"{ADV}::test_one_unreadable_document_does_not_stop_a_batch",
                f"{ADV}::test_an_unsupported_file_says_so_rather_than_guessing",
            ),
        ),
        Requirement(
            id="F7.5",
            statement="A long analysis can be stopped.",
            mechanism=(
                "Cancellation is checked between documents, and the interface locks and unlocks "
                "through the same state machine a conversion uses."
            ),
            implemented_by=(
                "src/markitdown_gui/engine/advisor.py",
                "src/markitdown_gui/gui/worker.py",
            ),
            verified_by=(f"{ADV}::test_an_analysis_can_be_stopped",),
        ),
    ],
)


HEADLESS_OPERATION = RequirementGroup(
    title="Operation without the interface",
    summary=(
        "The software is a desktop program, and until a scripted entry point existed that was "
        "the only way to drive it. Headless mode adds an entry point and not a capability: the "
        "same engine, the same converter allow-list, the same egress guard and the same logging "
        "policy."
    ),
    requirements=[
        Requirement(
            id="F8.1",
            statement="Documents can be converted without the interface, with the same options.",
            mechanism=(
                "A command line mirroring the interface's options runs the same engine. A "
                "failure in one file is recorded and the run continues, as it does in the "
                "interface. The built application dispatches to it when the command line asks "
                "for it, so no window is created where there is no desktop."
            ),
            implemented_by=("src/markitdown_gui/cli.py", "packaging/launcher.py"),
            verified_by=(
                f"{HEADLESS}::test_a_file_converts_and_is_written",
                f"{HEADLESS}::test_a_failed_file_does_not_stop_the_run",
                f"{HEADLESS}::test_asking_for_nothing_is_a_usage_error",
                f"{HEADLESS}::test_a_missing_source_is_reported_rather_than_crashing",
                f"{HEADLESS}::test_a_folder_with_nothing_convertible_says_so",
                f"{HEADLESS}::test_converting_and_analysing_at_once_is_refused",
            ),
            other_evidence=(
                "The installed application's self-check converts and analyses a document "
                "through the headless entry point, so the path is verified on the built "
                "artefact and not only in source."
            ),
        ),
        Requirement(
            id="F8.2",
            statement="A run reports in a form a pipeline can read what it did and what it lost.",
            mechanism=(
                "A JSON report records the settings used, each file's outcome with a typed "
                "failure reason, and the count of pages that produced no text. Exit status "
                "distinguishes complete success, partial failure, a usage error and nothing to "
                "do."
            ),
            implemented_by=("src/markitdown_gui/cli.py",),
            verified_by=(
                f"{HEADLESS}::test_the_report_records_what_was_done",
                f"{HEADLESS}::test_a_failure_is_reported_by_kind",
                f"{HEADLESS}::test_content_loss_is_reported",
                f"{HEADLESS}::test_the_analysis_report_carries_the_recommendation",
            ),
        ),
        Requirement(
            id="F8.3",
            statement="An interrupted run can be continued rather than repeated.",
            mechanism=(
                "``--resume`` skips files whose output is already present. Output is written as "
                "each file completes, so a run stopped at nine tenths keeps nine tenths."
            ),
            implemented_by=("src/markitdown_gui/cli.py",),
            verified_by=(f"{HEADLESS}::test_resume_skips_what_is_already_converted",),
        ),
    ],
)


LICENSING = RequirementGroup(
    title="Licence notices",
    summary=(
        "Every bundled component is under a permissive or weak-copyleft licence whose only "
        "obligation is retaining its notice. The notices ship with the product and must describe "
        "what ships."
    ),
    requirements=[
        Requirement(
            id="L1.1",
            statement="The shipped licence notices list exactly the components that ship.",
            mechanism=(
                "Notices are collected for the runtime packages pinned in the lockfile, which is "
                "also the set the SBOM itemises, and for PyInstaller, whose bootloader is compiled "
                "into the executable. Nothing else installed in the build environment is "
                "included. A shipped package that is missing, or installed at a version other "
                "than the one pinned, stops the collection, and therefore the build."
            ),
            implemented_by=("tools/collect_licences.py",),
            verified_by=(
                f"{LIC}::test_the_index_lists_exactly_what_ships",
                f"{LIC}::test_a_build_tool_is_not_listed_although_it_is_installed",
                f"{LIC}::test_pyinstaller_is_listed_because_its_bootloader_ships",
                f"{LIC}::test_each_listed_notice_file_is_written",
                f"{LIC}::test_a_shipped_package_that_is_not_installed_stops_the_collection",
                f"{LIC}::test_a_version_other_than_the_one_pinned_stops_the_collection",
                f"{LIC}::test_the_committed_notices_are_current",
            ),
        ),
    ],
)


ROBUSTNESS = RequirementGroup(
    title="Robustness",
    summary=(
        "All input is treated as potentially hostile, because a user may convert a document "
        "received from outside the organisation."
    ),
    requirements=[
        Requirement(
            id="F5.1",
            statement="A malformed document fails safely and is reported, never crashing.",
            mechanism=(
                "Every parse failure is caught and converted into a typed error. Content-based "
                "type detection handles a file whose extension does not match its content."
            ),
            implemented_by=("src/markitdown_gui/engine/converter.py",),
            verified_by=(
                f"{STRESS}::test_malformed_files_fail_safely",
                f"{STRESS}::test_extension_mismatch_does_not_crash",
            ),
        ),
        Requirement(
            id="F5.2",
            statement="An archive cannot write outside the area allocated to it.",
            mechanism=(
                "Extraction is confined to the per-run temporary directory. Nested archives "
                "terminate rather than recursing indefinitely, and a highly compressible archive "
                "does not exhaust memory."
            ),
            implemented_by=("src/markitdown_gui/engine/tempspace.py",),
            verified_by=(
                f"{STRESS}::test_archive_with_traversal_member_name",
                f"{STRESS}::test_nested_archives_are_handled",
                f"{STRESS}::test_highly_compressible_archive_does_not_exhaust_memory",
            ),
        ),
        Requirement(
            id="F5.3",
            statement="Filenames in any script or character set are handled.",
            mechanism=(
                "Input and output paths are handled as text throughout, with no assumption about "
                "the character set. Output filenames derive from the source stem."
            ),
            implemented_by=("src/markitdown_gui/engine/converter.py",),
            verified_by=(f"{STRESS}::test_awkward_filenames_convert_and_write",),
        ),
        Requirement(
            id="F5.4",
            statement="An externally referenced image is never fetched.",
            mechanism=(
                "Only images embedded as data are read. A reference to an external file is left "
                "untouched, because resolving it would constitute network access."
            ),
            implemented_by=("src/markitdown_gui/engine/ocr/merge.py",),
            verified_by=(
                f"{EST}::test_data_uri_extraction_ignores_external_references",
                f"{EST}::test_data_uri_stripping_preserves_alt_text",
            ),
        ),
        Requirement(
            id="F5.5",
            statement="Image export requires an explicit destination.",
            mechanism=(
                "Enabling export without selecting an output folder raises rather than choosing "
                "a location on the user's behalf."
            ),
            implemented_by=("src/markitdown_gui/engine/converter.py",),
            verified_by=(f"{IMG}::test_export_requires_an_output_folder",),
        ),
    ],
)


GROUPS: tuple[RequirementGroup, ...] = (
    OPERATING_CONSTRAINTS,
    CONVERSION,
    INGESTION,
    ADVICE,
    HEADLESS_OPERATION,
    INTERFACE,
    ROBUSTNESS,
    LICENSING,
)
