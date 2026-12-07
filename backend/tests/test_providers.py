import asyncio
import json

from app import providers


def test_map_answer_uses_schema_constrained_json(monkeypatch):
    request = {}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "answer": "500 kWh",
                                    "evidence_ids": ["ev-1"],
                                    "confidence": 0.9,
                                    "reporting_period": "FY2025",
                                    "unit": "kWh",
                                }
                            )
                        }
                    }
                ],
                "usage": {},
            }

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, headers, json):
            request.update(url=url, payload=json)
            return Response()

    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setenv("LLM_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setattr(providers.httpx, "AsyncClient", lambda timeout: Client())

    result = asyncio.run(
        providers.map_answer(
            "Energy use?",
            [
                {
                    "id": "ev-1",
                    "source_ref": "page:1",
                    "content": "Electricity use: 500 kWh",
                }
            ],
        )
    )

    assert result["answer"] == "500 kWh"
    assert request["url"] == "https://api.groq.com/openai/v1/chat/completions"
    format_spec = request["payload"]["response_format"]
    assert format_spec["type"] == "json_schema"
    assert format_spec["json_schema"]["strict"] is True
