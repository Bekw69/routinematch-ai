"""Skin tone from a selfie, the phototype and what it changes in the plan."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.ai.optimizer import spf
from app.main import _get_agent, app
from app.models import UserProfile
from app.storage import LocalStore

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"


def run_js(code):
    script = f"""
      const fs=require('fs'),vm=require('vm'),dir=process.argv[1],c={{prefs:{{lang:'ru'}},document:{{}},console}};vm.createContext(c);
      vm.runInContext(fs.readFileSync(dir+'/i18n.js','utf8')+fs.readFileSync(dir+'/selfie.js','utf8')
        +';globalThis.T={{skinToneFromPixels,phototypeFrom}}',c);
      console.log(JSON.stringify(c.T.run=(function(T){{ {code} }})(c.T)));"""
    return json.loads(subprocess.run(["node", "-e", script, str(FRONTEND)], capture_output=True, encoding="utf-8", check=True).stdout)


pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="Node is needed to run the browser code")


def picture(rgb, width=40, height=40):
    return f"(()=>{{const d=new Uint8ClampedArray({width * height * 4});for(let i=0;i<d.length;i+=4){{d[i]={rgb[0]};d[i+1]={rgb[1]};d[i+2]={rgb[2]};d[i+3]=255}};return d}})()"


@pytest.mark.parametrize("rgb,tone", [
    ((232, 200, 178), "very_light"), ((210, 165, 135), "light"), ((198, 150, 120), "intermediate"),
    ((180, 130, 100), "tan"), ((150, 100, 70), "brown"), ((110, 70, 48), "dark"), ((70, 44, 30), "dark"),
])
def test_skin_tone_from_colour(rgb, tone):
    found = run_js(f"return T.skinToneFromPixels({picture(rgb)},40,40)")
    assert found["tone"] == tone, found


@pytest.mark.parametrize("rgb,error", [((90, 120, 200), "no_skin"), ((30, 20, 16), "too_dark"), ((252, 250, 250), "too_bright")])
def test_bad_photos_are_refused(rgb, error):
    assert run_js(f"return T.skinToneFromPixels({picture(rgb)},40,40)") == {"error": error}


def test_phototype_leans_to_protection_without_an_answer():
    rows = run_js("""const tones=['very_light','light','intermediate','tan','brown','dark'];
      return tones.map(t=>[T.phototypeFrom(t,null),T.phototypeFrom(t,'burns'),T.phototypeFrom(t,'rarely_burns')])""")
    for photo_only, burns, rarely in rows:
        assert photo_only["source"] == "photo" and burns["source"] == "photo_and_answer"
        assert burns["phototype"] <= photo_only["phototype"] + 1 and burns["phototype"] <= rarely["phototype"]
    assert [r[0]["phototype"] for r in rows] == [1, 2, 2, 3, 4, 5]


def test_skin_that_burns_gets_spf_50():
    agent = _get_agent()
    for phototype in (1, 2):
        routine = agent.build_routine(UserProfile(domains=["skincare"], budget_usd=200, skin_type="oily", phototype=phototype),
                                      force_fast_local=True)
        sunscreen = next(s for s in routine.steps if s.slot == "sunscreen")
        assert spf(agent.catalog.by_id[sunscreen.product_id]) >= 50
        assert any("Фототип I–II" in reason for reason in sunscreen.match_reasons)


def test_phototype_is_saved_without_a_photo(tmp_path, monkeypatch):
    monkeypatch.setattr(app.state, "store", LocalStore(tmp_path / "photo.db"), raising=False)
    client = TestClient(app, headers={"X-Workspace-Id": "guest-photo"})
    client.post("/api/routine/generate", json={"domains": ["skincare"], "budget_usd": 100, "currency": "KZT"})
    body = {"skin_tone": "light", "sun_reaction": "burns", "phototype": 2, "phototype_source": "photo_and_answer"}
    profile = client.put("/api/workspace/phototype", json=body).json()["profile"]
    assert {k: profile[k] for k in body} == body
    assert client.put("/api/workspace/phototype", json={**body, "phototype": 7}).status_code == 422
    assert client.put("/api/workspace/phototype", json={**body, "image": "data:image/png;base64,AAAA"}).status_code == 200
    cleared = client.put("/api/workspace/phototype", json={}).json()["profile"]
    assert cleared["phototype"] is None and cleared["skin_tone"] is None
    assert "image" not in json.dumps(cleared)


def test_own_weak_sunscreen_gets_a_note():
    from app.ai.optimizer import owned_spf_note
    burns = UserProfile(domains=["skincare"], budget_usd=50, phototype=2)
    assert "SPF 30" in owned_spf_note("sunscreen", "Солнцезащитный крем SPF 30", burns)[0]
    assert owned_spf_note("sunscreen", "Крем SPF 50+", burns) == []
    assert owned_spf_note("sunscreen", "Крем SPF 30", burns.model_copy(update={"phototype": 4})) == []
    assert owned_spf_note("cleanser", "Гель SPF 15", burns) == []
