"""
tests/test_state_manager.py — Tests for state_manager.py

Covers:
  - load_state: returns empty state when no file exists (first run)
  - load_state: returns persisted data on subsequent runs
  - filter_new_items: returns all items when nothing is seen
  - filter_new_items: returns empty list when everything is seen
  - filter_new_items: returns only items with unseen IDs
  - filter_new_items: handles int and string ID comparison correctly
  - save_state: creates state.json with correct structure
  - save_state: merges new IDs into an existing state without duplicates
  - save_state: does not corrupt state when new lists are empty
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

import state_manager


class TestLoadState:
    def test_returns_empty_state_when_no_file_exists(self, tmp_path):
        missing = tmp_path / "state.json"
        with patch.object(state_manager, "STATE_PATH", missing):
            result = state_manager.load_state()

        assert result == {"seen_assignment_ids": [], "seen_announcement_ids": []}

    def test_returns_persisted_data_when_file_exists(self, tmp_path):
        state_file = tmp_path / "state.json"
        data = {
            "seen_assignment_ids": ["1", "2"],
            "seen_announcement_ids": ["10"],
        }
        state_file.write_text(json.dumps(data))

        with patch.object(state_manager, "STATE_PATH", state_file):
            result = state_manager.load_state()

        assert result["seen_assignment_ids"] == ["1", "2"]
        assert result["seen_announcement_ids"] == ["10"]


class TestFilterNewItems:
    def test_returns_all_items_when_nothing_is_seen(self):
        items = [{"id": 1}, {"id": 2}, {"id": 3}]
        result = state_manager.filter_new_items(items, [])
        assert result == items

    def test_returns_empty_list_when_all_items_seen(self):
        items = [{"id": 1}, {"id": 2}]
        result = state_manager.filter_new_items(items, [1, 2])
        assert result == []

    def test_returns_only_unseen_items(self):
        items = [{"id": 1}, {"id": 2}, {"id": 3}]
        result = state_manager.filter_new_items(items, [1, 3])
        assert len(result) == 1
        assert result[0]["id"] == 2

    def test_handles_string_ids_against_int_seen_ids(self):
        """Canvas IDs may come back as ints from the API but be stored as strings."""
        items = [{"id": "100"}, {"id": "200"}]
        result = state_manager.filter_new_items(items, [100])
        assert len(result) == 1
        assert result[0]["id"] == "200"

    def test_handles_int_ids_against_string_seen_ids(self):
        items = [{"id": 100}, {"id": 200}]
        result = state_manager.filter_new_items(items, ["100"])
        assert len(result) == 1
        assert result[0]["id"] == 200

    def test_empty_items_list_returns_empty(self):
        result = state_manager.filter_new_items([], [1, 2, 3])
        assert result == []


class TestSaveState:
    def test_creates_state_file_with_correct_structure(self, tmp_path):
        state_file = tmp_path / "state.json"
        initial_state = {"seen_assignment_ids": [], "seen_announcement_ids": []}

        new_assignments = [{"id": 1}, {"id": 2}]
        new_announcements = [{"id": 10}]

        with patch.object(state_manager, "STATE_PATH", state_file):
            state_manager.save_state(initial_state, new_assignments, new_announcements)
            result = json.loads(state_file.read_text())

        assert set(result["seen_assignment_ids"]) == {"1", "2"}
        assert set(result["seen_announcement_ids"]) == {"10"}

    def test_merges_with_existing_state_without_duplicates(self, tmp_path):
        state_file = tmp_path / "state.json"
        existing_state = {
            "seen_assignment_ids": ["1", "2"],
            "seen_announcement_ids": ["10"],
        }

        new_assignments = [{"id": 3}]
        new_announcements = [{"id": 10}]  # duplicate — should not be added twice

        with patch.object(state_manager, "STATE_PATH", state_file):
            state_manager.save_state(existing_state, new_assignments, new_announcements)
            result = json.loads(state_file.read_text())

        assert set(result["seen_assignment_ids"]) == {"1", "2", "3"}
        assert set(result["seen_announcement_ids"]) == {"10"}  # still only one

    def test_empty_new_lists_preserve_existing_state(self, tmp_path):
        state_file = tmp_path / "state.json"
        existing_state = {
            "seen_assignment_ids": ["5"],
            "seen_announcement_ids": ["99"],
        }

        with patch.object(state_manager, "STATE_PATH", state_file):
            state_manager.save_state(existing_state, [], [])
            result = json.loads(state_file.read_text())

        assert set(result["seen_assignment_ids"]) == {"5"}
        assert set(result["seen_announcement_ids"]) == {"99"}

    def test_saves_sorted_ids_for_deterministic_output(self, tmp_path):
        state_file = tmp_path / "state.json"
        initial_state = {"seen_assignment_ids": [], "seen_announcement_ids": []}
        new_assignments = [{"id": 30}, {"id": 10}, {"id": 20}]

        with patch.object(state_manager, "STATE_PATH", state_file):
            state_manager.save_state(initial_state, new_assignments, [])
            result = json.loads(state_file.read_text())

        # Should be sorted (as strings)
        ids = result["seen_assignment_ids"]
        assert ids == sorted(ids)
