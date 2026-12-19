"""One-shot local callback receiver; credentials stay out of chat and access logs."""
import asyncio

from aiohttp import web

from .auth0 import REDIRECT_URI
from .exceptions import AuthenticationError

RESPONSE_HEADERS = {
    'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer',
    'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'",
    'X-Content-Type-Options': 'nosniff',
}


def callback_app(challenge, result):
    async def callback(request):
        if request.host != 'localhost:8080' or result.done():
            return web.Response(status=400, text='Invalid or completed login.', headers=RESPONSE_HEADERS)
        try:
            code = challenge.accept_callback(REDIRECT_URI + '?' + request.rel_url.raw_query_string)
        except AuthenticationError:
            if challenge.consumed and not result.done():
                result.set_exception(AuthenticationError('Audi authorization declined; no tokens exchanged.'))
            return web.Response(status=400, text='Login refused or callback invalid.', headers=RESPONSE_HEADERS)
        result.set_result(code)
        # Clear the authorization code from the visible address bar.
        raise web.HTTPSeeOther('/done', headers=RESPONSE_HEADERS)

    async def done(request):
        text = ('Authorization received. Return to your terminal.'
                if result.done() else 'Waiting for local sign-in.')
        return web.Response(text=text, headers=RESPONSE_HEADERS)

    app = web.Application(client_max_size=16 * 1024)
    app.router.add_get('/myaudi-callback', callback, allow_head=False)
    app.router.add_get('/done', done)
    return app


async def browser_login(auth, notify_url, timeout=600, bind_host='localhost'):
    if bind_host not in {'localhost', '127.0.0.1', '::1'}:
        raise AuthenticationError('The callback receiver must bind to loopback only.')
    result = asyncio.get_running_loop().create_future()
    challenge = await auth.prepare_browser_login()
    runner = web.AppRunner(callback_app(challenge, result), access_log=None)
    await runner.setup()
    try:
        # Use a literal loopback address even if the hosts file overrides localhost.
        try:
            await web.TCPSite(runner, host='127.0.0.1' if bind_host == 'localhost' else bind_host, port=8080).start()
        except OSError:
            raise AuthenticationError('Cannot listen on localhost:8080; free that port before browser login.') from None
        notify_url(challenge.authorization_url)
        try:
            async with asyncio.timeout(min(timeout, 600)):
                code = await result
        except TimeoutError:
            raise AuthenticationError('Browser login timed out; no automatic retry.') from None
        return await auth.finish_browser_login(challenge, code)
    finally:
        if not result.done():
            result.cancel()
        await runner.cleanup()
