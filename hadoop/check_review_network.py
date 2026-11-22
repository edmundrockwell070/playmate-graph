"""Small connectivity diagnostic, not a crawler or alternative access route."""
import json
import time
import requests

session=requests.Session()
session.trust_env=False
session.proxies={'http':'http://127.0.0.1:7890','https':'http://127.0.0.1:7890'}
checks=[('store','https://store.steampowered.com/',None),
        ('review_api','https://api.steampowered.com/IUserReviewsService/GetAppReviews/v1/',
         {'input_json':json.dumps(dict(appid=730,filter=1,languages=['schinese','tchinese'],purchase_type=1,review_type=0,num_per_page=1,cursor='*'))})]
for name,url,params in checks:
    start=time.monotonic()
    try:
        with session.get(url,params=params,timeout=(5,12),stream=True) as response:
            print(json.dumps(dict(check=name,status=response.status_code,seconds=round(time.monotonic()-start,1))),flush=True)
    except requests.RequestException as exc:
        print(json.dumps(dict(check=name,error=type(exc).__name__,message=str(exc)[:300],seconds=round(time.monotonic()-start,1))),flush=True)
    time.sleep(2)
