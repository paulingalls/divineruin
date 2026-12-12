import pytest
from pack_files import pack_file

# Mortaen's authored domain supplies the death scene.
pytestmark = pytest.mark.pack_acceptance


class TestMortaensDomainScene:
    def test_mortaens_domain_scene_is_present_and_wellformed(self):
        import json

        scenes_path = pack_file("scenes.json")
        scenes = {s["id"]: s for s in json.loads(scenes_path.read_text())}
        scene = scenes.get("scene_mortaens_domain")
        assert scene is not None, "Mortaen's Domain scene missing from scenes.json"
        assert scene["type"] == "event"
        assert scene["name"] == "Mortaen's Domain"
        assert scene["instructions"].strip()  # non-empty DM narration directive
        assert isinstance(scene["beats"], list) and scene["beats"]
