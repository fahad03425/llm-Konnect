import asyncio
import httpx
from fastapi import FastAPI
from app.core.workload import AnalyticsAdmissionMiddleware


def test_dashboard_overload_leaves_chat_responsive_and_releases_slots():
    async def run():
        app = FastAPI()
        app.add_middleware(AnalyticsAdmissionMiddleware, limit=2)
        release = asyncio.Event()
        started = asyncio.Event()
        active = 0

        @app.get('/api/analytics/slow')
        async def slow():
            nonlocal active
            active += 1
            if active == 2:
                started.set()
            await release.wait()
            return {'ok': True}

        @app.get('/api/chat/test')
        async def chat():
            return {'answer': 'Hello'}

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://test') as client:
            first = [asyncio.create_task(client.get('/api/analytics/slow')) for _ in range(2)]
            await asyncio.wait_for(started.wait(), 2)
            rejected = await asyncio.gather(*[client.get('/api/analytics/slow') for _ in range(40)])
            assert all(r.status_code == 503 and r.headers['Retry-After'] == '15' for r in rejected)
            answer = await asyncio.wait_for(client.get('/api/chat/test'), 2)
            assert answer.json()['answer'] == 'Hello'
            release.set()
            assert all(r.status_code == 200 for r in await asyncio.gather(*first))
            assert (await client.get('/api/analytics/slow')).status_code == 200
    asyncio.run(run())
