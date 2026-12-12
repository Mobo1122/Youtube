import pytest
from pathlib import Path
from src.config import load_config, load_channel_config


class TestPipelineConfig:
    def test_load_config_from_yaml(self, tmp_path):
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            """
anthropic:
  api_key: "test-key"
  model: "claude-sonnet-4-5-20250929"
elevenlabs:
  api_key: "test-key"
  default_voice_id: "JBFqnCBsd6RMkjVDRZzb"
fal:
  api_key: "test-key"
output_dir: "./output"
"""
        )
        config = load_config(config_file)
        assert config.anthropic.api_key == "test-key"
        assert config.anthropic.model == "claude-sonnet-4-5-20250929"
        assert config.output_dir == Path("./output")

    def test_config_env_override(self, monkeypatch, tmp_path):
        config_file = tmp_path / "config.yaml"
        config_file.write_text(
            """
anthropic:
  api_key: "yaml-key"
elevenlabs:
  api_key: "yaml-key"
fal:
  api_key: "yaml-key"
output_dir: "./output"
"""
        )
        monkeypatch.setenv("ANTHROPIC_API_KEY", "env-key")
        config = load_config(config_file)
        assert config.anthropic.api_key == "env-key"

    def test_missing_config_file_raises(self):
        with pytest.raises(FileNotFoundError):
            load_config(Path("/nonexistent/config.yaml"))


class TestChannelConfig:
    def test_load_channel_config(self, tmp_path):
        channel_file = tmp_path / "tech_channel.yaml"
        channel_file.write_text(
            """
name: "tech_channel"
niche: "technology explainers"
target_audience: "tech enthusiasts 18-35"
tone: "informative but casual"
video_length_minutes: 8
voice_id: "custom-voice-123"
music_style: "ambient electronic"
upload_schedule:
  days: ["monday", "thursday"]
  time: "14:00"
  timezone: "US/Eastern"
  privacy: "private"
"""
        )
        channel = load_channel_config(channel_file)
        assert channel.name == "tech_channel"
        assert channel.niche == "technology explainers"
        assert channel.voice_id == "custom-voice-123"

    def test_channel_with_thumbnail_templates(self, tmp_path):
        channel_file = tmp_path / "branded_channel.yaml"
        channel_file.write_text(
            """
name: "horror_sleep"
niche: "horror stories"
thumbnail_style: "dark navy starfield, ajar door motif"
thumbnail_templates:
  - "Template A: centered door"
  - "Template B: split composition"
  - "Template C: bird's-eye view"
  - "Template D: dramatic close-up"
"""
        )
        channel = load_channel_config(channel_file)
        assert len(channel.thumbnail_templates) == 4
        assert channel.thumbnail_templates[0] == "Template A: centered door"
        assert "horror" in channel.niche

    def test_channel_without_templates_defaults_empty(self, tmp_path):
        channel_file = tmp_path / "minimal.yaml"
        channel_file.write_text('name: "minimal_channel"\n')
        channel = load_channel_config(channel_file)
        assert channel.thumbnail_templates == []

    def test_missing_channel_file_raises(self):
        with pytest.raises(FileNotFoundError):
            load_channel_config(Path("/nonexistent/channel.yaml"))

    def test_enabled_defaults_true(self, tmp_path):
        channel_file = tmp_path / "default_enabled.yaml"
        channel_file.write_text('name: "default_channel"\n')
        channel = load_channel_config(channel_file)
        assert channel.enabled is True

    def test_enabled_can_be_set_false(self, tmp_path):
        channel_file = tmp_path / "paused.yaml"
        channel_file.write_text(
            'name: "paused_channel"\nenabled: false\n'
        )
        channel = load_channel_config(channel_file)
        assert channel.enabled is False
