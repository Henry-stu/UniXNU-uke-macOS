"""Read-only Pad 7 input checks. No checkout, network by opt-in, no device access."""
import argparse, hashlib, json, subprocess, sys, urllib.request
from pathlib import Path
ap = argparse.ArgumentParser()
ap.add_argument('repo', type=Path, help='device repo, not the core repo')
ap.add_argument('--rev', default='HEAD')
ap.add_argument('--verify-bt', action='store_true', help='verify two pinned public source files in memory')
ap.add_argument('--tree', type=Path, help='assembled build tree after unixnu tree')
a = ap.parse_args()
def git(*args):
    return subprocess.check_output(['git','-C',str(a.repo),*args])
rev=git('rev-parse','--verify','--end-of-options',a.rev+'^{commit}').decode().strip()
print('Device revision',rev)
files=set(git('ls-tree','-r','--name-only',rev).decode().splitlines())
required=set()
def need(folder, names):
    required.update(folder+'/'+f for f in names.split())
need('package','WifiAth11k.cpp WifiProbe.cpp WifiNet.cpp BluetoothProbe.cpp UkeBluetoothClock.c BluetoothFirmware.c UkeVideoProbe.cpp Sm7675VideoCc.c Sm8550AppsSmmu.c UkeLastLog.c BootWatchdogPolicy.c CrashLogProbe.c uke_usb.c UsbProbe.cpp QcomDwc3Platform.c qcom-usb-debug/scripts/build.py')
need('scripts','build-ath11k-wifi.py build-wcn6750-qmi.py build-boot-log.py build-uke-usb.py build-qcom-usb-debug.py build-qcom-dwc3.py build-qca-bluetooth.py build-ufs-log.py usb-xdci-26C5035r.json usb-xhci-26C5035r.json')
need('drivers/Ath12kWifi/tools','prepare-ath11k.py prepare.sh pin-headers.sh prepare-mac80211.py prepare-crypto.py prepare-cfg80211-events.py prepare-cfg80211-native.py apply-ath12k-patches.py apply-os-patches.py stage-wcn6750-qmi.py sources.txt source-lock.json')
need('drivers/QcaBluetooth','tools/prepare-linux.py tools/source-lock.json include/qbt.h src/qbt_core.c src/qbt_linux.c src/qbt_geni.c src/qbt_tty.c')
need('drivers','QcomDwc3/QcomDwc3.cpp QcomIris/src/IrisCore.c QcomIris/tools/source-lock.json ShengUfs/RootDiagnostics.h')
missing=sorted(required-files)
print('Static paths present',len(required)-len(missing),'of',len(required))
for f in missing: print('MISSING',f)
errors=len(missing)
def lock(name):
    return json.loads(git('show',rev+':drivers/'+name+'/tools/source-lock.json'))
def check(label,data,expected):
    global errors
    ok=hashlib.sha256(data).hexdigest()==expected
    errors+=int(not ok)
    print('SHA256 OK' if ok else 'HASH MISMATCH',label,len(data))
if a.verify_bt:
    bt=lock('QcaBluetooth')
    import re
    if bt['repository']!='https://github.com/ianchb/sm8550-mainline' or not re.fullmatch('[a-f0-9]{40}',bt['commit']):
        sys.exit('Unexpected Bluetooth source, review source-lock.json')
    for name in ['drivers/bluetooth/btqca.c','drivers/bluetooth/btqca.h']:
        url='https://raw.githubusercontent.com/ianchb/sm8550-mainline/'+bt['commit']+'/'+name
        try:
            with urllib.request.urlopen(url,timeout=12) as r: check(name,r.read(2000000),bt['files'][name])
        except OSError as exc:
            print('NOT VERIFIED', name, exc)
            errors+=1
if a.tree:
    for path in ['drivers/Ath12kWifi/deps/linux/drivers/net/wireless/ath/ath11k/'+n for n in ['Makefile','core.c','qmi.c','dp_rx.c','mac.c']]+['drivers/Ath12kWifi/deps/linux/drivers/soc/qcom/qmi_encdec.c','drivers/Ath12kWifi/tools/prepare.sh','drivers/QcaBluetooth/tools/prepare-linux.py','kits/uke/qcom-usb-debug/scripts/build.py']:
        if not (a.tree/path).is_file(): print('CHECK TREE',path); errors+=1
    for name,digest in lock('QcomIris')['linux']['files'].items():
        path=a.tree/'drivers/QcomIris/deps/linux'/name
        if path.is_file(): check(name,path.read_bytes(),digest)
        else: print('CHECK IRIS TREE',path); errors+=1
    fw=a.tree/'.cache/firmware/uke-video-4.0.4/vpu30_2v.mbn'
    print('Video firmware visible' if fw.is_file() and fw.stat().st_size>0 else 'WARN video firmware missing or empty, check Iris inclusion',fw)
else: print('Assembled tree not checked. Pass --tree after assembly.')
sys.exit(1 if errors else 0)
