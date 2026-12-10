"""Optional Windows transport for WSL installations using a localhost-only proxy.

Executed by the configured Windows Python, with a JSON request on stdin. Only
the public Steam endpoints used by review analysis and the player board are accepted.
"""
import json
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, ProxyHandler, build_opener


def main():
    query = json.load(sys.stdin)
    allowed = {'https://store.steampowered.com/api/storesearch/',
               'https://store.steampowered.com/api/appdetails',
               'https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/',
               'https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/'}
    if query['url'] not in allowed:
        raise ValueError('Unsupported endpoint')
    proxy = query.get('proxy')
    opener = (build_opener(ProxyHandler({'http':proxy, 'https':proxy}))
              if proxy else build_opener())
    request = Request(query['url']+'?'+urlencode(query['params']), headers={'User-Agent':'PlayMate-Graph-Research-Pilot/1.0'})
    try:
        with opener.open(request,timeout=20) as response:
            payload = response.read(2_000_001)
            if len(payload) > 2_000_000:
                raise ValueError('Response too large')
            result = {'status':response.status, 'body':json.loads(payload),
                      'headers':{'X-eresult':response.headers.get('X-eresult')}}
    except HTTPError as exc:
        result = {'status':exc.code, 'headers':{'Retry-After':exc.headers.get('Retry-After')}}
        exc.close()
    except (URLError, TimeoutError) as exc:
        result = {'status':0, 'headers':{}, 'network_error':type(getattr(exc, 'reason', exc)).__name__}
    print(json.dumps(result,ensure_ascii=False))


if __name__ == '__main__':
    main()
