from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from django.test import override_settings

from apps.accounts.models import Utilisateur
from apps.planning.models import ProgrammationHebdo, ProgrammationVersion, SeanceVersion
from tests.test_suivi_ep5 import SIGN_URL, get_reauth_token, lot_payload, session_fixture


def _session_payload(session: SeanceVersion) -> dict[str, Any]:
    return {
        "date": session.date.isoformat(),
        "heure_debut": session.heure_debut.strftime("%H:%M"),
        "heure_fin": session.heure_fin.strftime("%H:%M"),
        "module_id": str(session.module_id) if session.module_id else None,
        "intitule_source": session.intitule_source,
        "match_methode": session.match_methode,
        "match_confiance": (
            float(session.match_confiance) if session.match_confiance is not None else None
        ),
        "enseignant_id": str(session.enseignant_id) if session.enseignant_id else None,
        "enseignant_source": session.enseignant_source,
        "type_seance": session.type_seance,
        "origine_seance_id": (
            str(session.origine_seance_id) if session.origine_seance_id else None
        ),
    }


@pytest.mark.django_db
@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "planning-revision-tests",
        }
    }
)
def test_director_can_resolve_audited_conflict_for_signed_non_completed_session() -> None:
    env = session_fixture("planning-manual-revision")
    director = env["director"]
    delegate = env["delegate"]
    official = env["version"]
    client = env["client"]
    assert isinstance(director, Utilisateur)
    assert isinstance(delegate, Utilisateur)
    assert isinstance(official, ProgrammationVersion)

    current = list(
        SeanceVersion.unscoped.filter(version=official).order_by("date", "heure_debut")
    )
    assert len(current) == 2
    token = get_reauth_token(client)
    for occurrence in current:
        signed = client.post(
            SIGN_URL,
            lot_payload(
                env["classe"],
                occurrence,
                token=token,
                status="NON_EFFECTUE",
            ),
            format="json",
        )
        assert signed.status_code == 201, signed.data
    client.force_login(director)

    revised = [_session_payload(item) for item in current]
    revised[0]["heure_debut"] = "09:15"
    revised[0]["heure_fin"] = "10:15"
    url = f"/api/v1/programmations/{official.programmation_id}/revisions/"
    payload = {
        "base_version_id": str(official.pk),
        "motif_revision": "Correction horaire demandée par la direction",
        "seances": revised,
    }

    forged_status_payload = {
        **payload,
        "seances": [{**revised[0], "statut_suivi": "EFFECTUE"}, revised[1]],
    }
    rejected = client.post(url, forged_status_payload, format="json")
    assert rejected.status_code == 400, rejected.data

    prepared = client.post(url, payload, format="json")
    assert prepared.status_code == 201, prepared.data
    assert prepared.data["statut"] == ProgrammationVersion.Statut.A_VALIDER
    revision_id = prepared.data["id"]

    new_rows = list(
        SeanceVersion.unscoped.filter(version_id=revision_id).order_by("date", "heure_debut")
    )
    assert new_rows[0].statut_suivi == SeanceVersion.StatutSuivi.NON_RENSEIGNE
    assert new_rows[1].statut_suivi == SeanceVersion.StatutSuivi.NON_EFFECTUE
    programming = ProgrammationHebdo.unscoped.get(pk=official.programmation_id)
    assert programming.version_courante_id == official.pk

    published = client.post(
        f"/api/v1/programmations/{programming.pk}/versions/{revision_id}/validate/",
        {},
        format="json",
    )
    assert published.status_code == 200, published.data
    assert published.data["statut"] == ProgrammationVersion.Statut.OFFICIELLE
    assert (
        ProgrammationHebdo.unscoped.get(pk=programming.pk).version_courante_id
        == UUID(revision_id)
    )
    assert SeanceVersion.unscoped.get(pk=current[0].pk).conflit_revision is True

    resolved = client.post(
        f"/api/v1/seances/{current[0].seance_id}/resoudre-conflit-revision/",
        {},
        format="json",
    )
    assert resolved.status_code == 200, resolved.data
    assert resolved.data["count"] == 1
    assert SeanceVersion.unscoped.get(pk=current[0].pk).conflit_revision is False
