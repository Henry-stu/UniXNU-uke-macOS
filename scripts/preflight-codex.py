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
    import os
    t=a.tree.resolve()
    def exists(path):
        global errors
        if path.is_file(): return True
        print('MISSING',path)
        errors+=1
        return False
    wifi=t/'drivers/Ath12kWifi'
    for name in ['Makefile','core.c','qmi.c','dp_rx.c','mac.c']:
        exists(wifi/'deps/linux/drivers/net/wireless/ath/ath11k'/name)
    exists(wifi/'deps/linux/drivers/soc/qcom/qmi_encdec.c')
    exists(wifi/'tools/prepare.sh')
    if not any((t/folder/'qcom-usb-debug/scripts/build.py').is_file() for folder in ['kits/uke','package']):
        print('WARN check UNIXNU_QCOM_USB_DEBUG_MODULE override')
    bt=t/'drivers/QcaBluetooth'
    if (bt/'include/qbt.h').is_file():
        exists(bt/'tools/prepare-linux.py')
    else:
        bases=([Path(os.environ['UNIXNU_DEVICE'])] if os.environ.get('UNIXNU_DEVICE') else [])+[t/'device',a.repo]
        b=next((x/'drivers/QcaBluetooth' for x in bases if (x/'drivers/QcaBluetooth/include/qbt.h').is_file()),None)
        print('INFO optional legacy Bluetooth skipped. Check UNIXNU_DEVICE for later separate build. Candidate:',b)
    iris=t/'drivers/QcomIris'
    if not (iris/'src/IrisCore.c').is_file():
        iris=(t/'kits/uke').resolve().parent/'drivers/QcomIris'
    fw=t/'.cache/firmware/uke-video-4.0.4/vpu30_2v.mbn'
    if (t/'kits/uke/UkeVideoProbe.cpp').is_file() and (iris/'src/IrisCore.c').is_file() and fw.is_file():
        print('Iris active:',iris)
        if not fw.stat().st_size: print('WARN empty video firmware')
        for name,digest in lock('QcomIris')['linux']['files'].items():
            path=iris/'deps/linux'/name
            if exists(path): check(name,path.read_bytes(),digest)
        smmu=t/'kits/ArmSmmu4K/ArmSmmu4K.h'
        if exists(smmu) and 'ArmSmmu4KDevice' not in smmu.read_text(encoding='utf-8'):
            print('WARN check ArmSmmu4KDevice with IrisMmu.c before Link')
    else:
        print('WARN Iris conditional build inactive. Check UkeVideoProbe.cpp, IrisCore.c and',fw)
else: print('Assembled tree not checked. Pass --tree after assembly.')
sys.exit(1 if errors else 0)
