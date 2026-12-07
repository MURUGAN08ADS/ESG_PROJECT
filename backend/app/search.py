import os

import httpx


async def brave_search(query: str, limit: int = 5):
    api_key = os.getenv("BRAVE_SEARCH_API_KEY")
    if not api_key:
        return []

    async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
        response = await client.get(
            "https://api.search.brave.com/res/v1/web/search",
            params={"q": query, "count": limit},
            headers={
                "Accept": "application/json",
                "X-Subscription-Token": api_key,
            },
        )
        response.raise_for_status()
    payload = response.json()
    return [
        {
            "url": str(item["url"]),
            "title": str(item.get("title", "")),
            "description": str(item.get("description", "")),
        }
        for item in payload.get("web", {}).get("results", [])
        if isinstance(item, dict) and isinstance(item.get("url"), str)
    ]
