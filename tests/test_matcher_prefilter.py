from unittest.mock import patch
from src.ai.matcher import evaluate_single_job


def test_evaluate_single_job_prefilter_blocks_german_c1_and_sap_without_llm():
    with patch("src.ai.matcher.route_ai_evaluation") as mock_ai:
        res_lang = evaluate_single_job({
            "title": "Python Backend Developer",
            "company": "TestCo",
            "location": "Berlin",
            "description": "Wir suchen Python Entwickler. Verhandlungssichere Deutschkenntnisse (C1/C2) erforderlich.",
        })
        res_sap = evaluate_single_job({
            "title": "SAP ABAP Senior Consultant",
            "company": "ERP AG",
            "location": "Munich",
            "description": "5+ Jahre Erfahrung mit SAP HANA und ABAP Entwicklung.",
        })

    mock_ai.assert_not_called()
    assert res_lang["status"] == "REJECTED_LANGUAGE"
    assert res_sap["status"] in ("REJECTED_TECH_MISMATCH", "REJECTED_PREFILTER", "REJECTED_SENIORITY_EXP")
