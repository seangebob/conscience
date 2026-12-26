import os
import tempfile

# Before anything imports conscience.db, which reads this once to decide where the
# owner's data lives: no test may ever reach the real data directory, even to
# read it. A test that did once passed on the owner's machine only because
# their real memory.db happened to have the tables it needed, and failed on CI
# where it did not. Subprocess tests inherit this too.
_ISOLATED = tempfile.mkdtemp(prefix="conscience-tests-")
os.environ["CONSCIENCE_DATA_DIR"] = _ISOLATED

import pytest  # noqa: E402

from conscience import netguard  # noqa: E402


@pytest.fixture(autouse=True)
def no_network():
    """Every test runs with outbound networking disabled."""
    netguard.install()
    yield
    netguard.uninstall()


# -- the quick set ---------------------------------------------------------------
# `uv run pytest -m quick`: a few seconds, one or more tests from every stage and
# every privacy guarantee, needing neither model. The full suite (`uv run pytest`,
# run by hand) is what catches regressions; this is the check anyone can run in
# a moment after changing something, or before trusting a fresh clone.
# Kept here, in one list, so the set is easy to read and change; tests/test_quick.py
# fails if a name below stops being a real test.
QUICK = {
    # privacy: nothing leaves, nothing is written where it shouldn't be
    "test_no_network.py": ["test_guard_is_active_in_tests", "test_tcp_connect_blocked",
                           "test_dns_blocked", "test_loopback_allowed"],
    "test_dependencies.py": ["test_no_cloud_sdks_in_lockfile"],
    "test_db.py": ["test_snapshot_rejects_writes", "test_the_test_suite_cannot_see_the_real_data_directory",
                   "test_personal_database_permissions_are_private_even_with_permissive_umask"],
    "test_synced_location.py": ["test_open_memory_refuses_synced_folder", "test_known_sync_roots_are_synced"],
    "test_embed.py": ["test_onnxruntime_is_loaded_with_its_telemetry_off",
                      "test_nothing_else_imports_onnxruntime", "test_normalize"],
    "test_netlog.py": ["test_an_outside_channel_or_one_made_on_the_run_s_behalf_fails_it",
                       "test_the_control_must_be_caught_or_the_log_cannot_vouch"],
    "test_visual_export_destinations.py": ["test_visual_refuses_a_link_into_synced_storage",
                                           "test_any_link_is_refused_even_to_a_local_folder",
                                           "test_a_parent_swapped_for_a_link_after_the_check_is_caught"],
    "test_netlog_capture_health.py": ["test_capture_problem_needs_samples_with_the_parsed_columns_and_a_process",
                                      "test_the_raw_capture_is_owner_only_from_the_start"],
    "test_snapshot.py": ["test_source_is_untouched", "test_snapshot_files_are_read_only"],
    "test_unread.py": ["test_nothing_is_written_to_either_database"],
    "test_messages_script.py": ["test_never_writes"],
    "test_review_run.py": ["test_nothing_personal_is_printed_and_the_file_is_owner_only"],
    # M0–M1: reading chat.db
    "test_doctor.py": ["test_report_exit_status_and_output"],
    "test_start.py": ["test_start_builds_the_page_and_prints_counts_only"],
    "test_failures.py": ["test_every_failure_has_a_message_a_fix_and_a_place_in_the_docs"],
    "test_schema_contract.py": ["test_a_complete_database_satisfies_the_contract"],
    "test_sources.py": ["test_source_protocol_is_satisfied"],
    "test_attributed_body.py": ["test_falls_back_to_markers_when_library_rejects_blob",
                                "test_markers_reject_length_past_end"],
    "test_ingest.py": ["test_cli_ingest_end_to_end", "test_both_epochs_ingest_to_the_same_instant",
                       "test_report_counts_and_coverage", "test_orphan_group_message_resolved_by_room_name"],
    # M2: who is who
    "test_handles.py": ["test_differently_written_numbers_share_one_key",
                        "test_resolve_classifies_every_handle"],
    "test_contacts.py": ["test_reads_contacts_with_names_and_handles"],
    "test_people.py": ["test_contact_gives_a_name_and_joins_its_handles",
                       "test_handles_are_not_merged_without_contact_evidence",
                       "test_owner_handles_collapse_into_one_self_person"],
    "test_overrides.py": ["test_merge_joins_two_people"],
    "test_suggest.py": ["test_suggestions_are_stored_and_nothing_is_merged"],
    "test_verify.py": ["test_a_clean_resolution_passes_everything"],
    # M3: the graph
    "test_graph.py": ["test_the_whole_chain_runs_in_order_and_again", "test_an_edge_names_the_messages_behind_it",
                      "test_direct_messages_become_an_edge_each_way"],
    "test_ner.py": ["test_a_city_in_ordinary_writing_is_found", "test_the_model_runs_with_networking_blocked"],
    "test_graph_verify.py": ["test_a_clean_graph_passes_everything", "test_the_report_prints_no_message_text"],
    # M4: shapes
    "test_frequency.py": ["test_the_series_spans_the_whole_corpus_not_just_the_busy_part"],
    "test_shapes.py": ["test_each_pattern_reads_as_its_shape",
                       "test_the_same_weeks_three_years_running_is_a_season"],
    "test_signal_verify.py": ["test_a_clean_build_passes_every_invariant", "test_building_shapes_prints_no_names"],
    # M5: windows and picks
    "test_windows.py": ["test_a_conversation_is_cut_into_windows_in_order", "test_a_second_run_embeds_nothing"],
    "test_select.py": ["test_every_relationship_with_a_shape_gets_k_windows"],
    # M6: narration that cannot state anything uncited
    "test_narrate.py": ["test_a_clean_answer_is_kept_and_cites_the_messages_its_numbers_showed",
                        "test_a_sentence_without_a_citation_is_rejected_not_repaired",
                        "test_a_server_off_this_machine_is_refused_before_anything_is_sent",
                        "test_a_clean_narration_passes_every_check",
                        "test_the_setup_hint_starts_ollama_with_its_cloud_features_off",
                        "test_a_server_not_confirmed_private_is_refused_with_what_to_do",
                        "test_the_real_check_refuses_the_stand_in_and_sends_it_nothing"],
    # M7: the check, and saying so when it fails
    "test_ground.py": ["test_a_fresh_judged_run_passes_every_invariant", "test_a_verifier_below_the_bar_says_so",
                       "test_agreement_is_scored_on_the_held_out_half_only"],
    "test_planted.py": ["test_score_counts_catches_by_kind_and_false_alarms"],
    # M8: the page
    "test_visual.py": ["test_a_known_gap_fades_and_returns", "test_every_citation_opens_the_message_it_cites",
                       "test_the_page_names_nothing_outside_its_folder", "test_message_text_never_becomes_markup"],
    # M9: the demo
    "test_demo.py": ["test_every_handle_is_made_up", "test_the_script_refuses_the_real_data_folder",
                     "test_the_watch_sees_an_attempt_even_when_it_is_swallowed"],
    "test_quick.py": ["test_every_quick_test_exists"],
}


def pytest_configure(config):
    config.addinivalue_line("markers", "quick: the few-second check (`pytest -m quick`)")


def pytest_collection_modifyitems(config, items):
    for item in items:
        if getattr(item, "originalname", item.name) in QUICK.get(item.path.name, ()):
            item.add_marker(pytest.mark.quick)
