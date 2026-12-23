import json,subprocess
from pathlib import Path
from devices import is_mtp,split
from engine import safe_path

def reveal_item(root,relative,device_id=None,resolve_only=False):
    if is_mtp(root):
        device,path=split(root)
        request=dict(device=device,path=path.rstrip('\\')+'\\'+relative.replace('/','\\'),deviceId=device_id or '')
    else:request=dict(path=str(safe_path(root,relative)))
    request['resolveOnly']=resolve_only
    result=subprocess.run([str(Path(__file__).resolve().parents[1]/'vendor'/'Reveal.exe')],input=json.dumps(request),capture_output=True,text=True,encoding='utf-8',timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
    try:data=json.loads(result.stdout.lstrip('\ufeff'))
    except ValueError:raise RuntimeError('Explorer could not resolve the file location')
    if not data['ok']:raise RuntimeError(data['error'])
    return data['path']

def reveal_row(plan,row,opener=reveal_item):
    opened=[];errors=[]
    for side,root,entry in [('Left',plan.left,row.left),('Right',plan.right,row.right)]:
        if entry is None:continue
        try:
            opener(root,row.path,plan.device_ids.get(root))
            opened.append(side)
        except Exception as error:errors.append(side+': '+str(error))
    return opened,errors
