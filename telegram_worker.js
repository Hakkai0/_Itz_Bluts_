export default {
  async fetch(request) {
    const u = new URL(request.url);
    const upstream = 'https://api.telegram.org' + u.pathname + u.search;
    const r = await fetch(upstream, {
      method: request.method,
      headers: { 'Content-Type': request.headers.get('content-type') || 'application/json' },
      body: (request.method === 'GET' || request.method === 'HEAD') ? undefined : request.body,
      redirect: 'follow'
    });
    return new Response(r.body, { status: r.status, headers: { 'Content-Type': r.headers.get('content-type') || 'application/json' } });
  }
};
