import os,time,urllib.request,json
url=os.environ['MONITOR_URL'].rstrip('/');token=os.environ['AGENT_TOKEN']
while True:
 start=time.monotonic();ok=False
 try:
  with urllib.request.urlopen('https://www.google.com/generate_204',timeout=8) as r:ok=r.status==204
 except Exception:pass
 data=json.dumps({'ok':ok,'ms':round((time.monotonic()-start)*1000,2)}).encode()
 try:urllib.request.urlopen(urllib.request.Request(url+'/api/sample',data=data,headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'}),timeout=10).close()
 except Exception as e:print('Upload failed:',e)
 time.sleep(60)
