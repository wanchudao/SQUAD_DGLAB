"""Build both self-contained products from the locked isolated environment."""
import argparse
import hashlib
import importlib.metadata as metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from squad_v2 import VERSION
from squad_v2.suppression_models import model_guide

def is_unused_desktop_qt_asset(relative_path):
    qt = '_internal/PySide6/'
    return relative_path in {
        qt + 'Qt6QuickTimeline.dll',
        qt + 'Qt6QuickTimelineBlendTrees.dll',
    } or relative_path.startswith((
        qt + 'qml/QtQuick/Timeline/',
        qt + 'qml/QtQuick/VirtualKeyboard/',
    ))


def stage_desktop_materials(folder):
    docs_source = ROOT / 'docs/qt_ui'
    docs = folder / '说明'
    docs.mkdir(exist_ok=True)
    shutil.copy2(ROOT / 'README.md', folder / 'README.md')
    guide = '雷霆2.0_候选版验收.md'
    shutil.copy2(docs_source / guide, docs / guide)

    licenses = folder / '第三方许可'
    licenses.mkdir(exist_ok=True)
    shutil.copy2(docs_source / '第三方许可.md', licenses / '来源说明.md')
    for notice in sorted((docs_source / 'licenses').glob('*.txt')):
        shutil.copy2(notice, licenses / notice.name)
    python_version = '.'.join(map(str, sys.version_info[:3]))
    shutil.copy2(Path(sys.base_prefix) / 'LICENSE.txt',
                 licenses / f'CPython-{python_version}-LICENSE.txt')


def build(kind,build_root=None):
    desktop=kind=='desktop';name='SQUAD_DGLAB' if desktop else 'SQUAD_DGHUB'
    build_root=build_root or ROOT/'.build'
    data=[('model/B_v2_fp32.onnx','model'),('model/B_v2_fp32.json','model'),('model/UPSTREAM_MODEL_LICENSE.txt','model'),('model/suppression_thunder3','model/suppression_thunder3'),('model/suppression_thunder2','model/suppression_thunder2'),('model/vehicle','model/vehicle'),('runtime/waveform_catalog.json','runtime')]
    if desktop:data.extend([('runtime/waveforms.json','runtime'),('runtime/relay','runtime/relay'),('runtime/node','runtime/node'),('config.ini','.'),('squad_v2/qml','squad_v2/qml')])
    else:data.append(('dghub/manifest.json','dghub'))
    cmd=[sys.executable,'-m','PyInstaller','--noconfirm','--clean','--onedir','--windowed','--name',name,'--distpath',str(build_root/'frozen'),'--workpath',str(build_root/'work'/kind),'--specpath',str(build_root/'specs'),'--collect-binaries','onnxruntime','--collect-all','windows_capture','--exclude-module','torch','--exclude-module','ultralytics','--exclude-module','mss','--exclude-module','pytest']
    if desktop:
        cmd.extend(['--icon', str(ROOT / 'squad_v2/qml/assets/squad_x_dglab_program_icon.png')])
        for module in ('tkinter','squad_v2.gui','squad_v2.firewall_dialog','squad_v2.selfcheck','PySide6.QtWidgets','PySide6.QtWebEngineCore','PySide6.QtWebEngineQuick','PySide6.QtQuick3D','PySide6.QtMultimedia'):
            cmd.extend(['--exclude-module',module])
    else:
        for module in ('tkinter','PIL','qrcode','squad_v2.gui','squad_v2.transport','squad_v2.api','squad_v2.firewall_dialog','squad_v2.firewall_access'):
            cmd.extend(['--exclude-module',module])
        cmd.extend(['--exclude-module','PySide6','--exclude-module','squad_v2.qt_bridge','--exclude-module','squad_v2.qt_runner','--exclude-module','squad_v2.qt_selfcheck'])
    for source,target in data:cmd.extend(['--add-data',str(ROOT/source)+';'+target])
    cmd.append(str(ROOT/('qt_desktop.py' if desktop else 'plugin_entry.py')))
    # A developer application's PATH can contain unrelated ICU/OpenSSL binaries.
    # Qt's Windows ICU facade must resolve against Windows, never a PDF tool's
    # same-named ICU library. Keep dependency discovery independent of that PATH.
    build_env=os.environ.copy()
    windows=Path(os.environ.get('WINDIR',r'C:\Windows'))
    build_env['PATH']=os.pathsep.join(map(str,(Path(sys.executable).parent,windows/'System32',windows)))
    for key in ('PYTHONHOME','PYTHONPATH','QT_PLUGIN_PATH','QT_QPA_PLATFORM_PLUGIN_PATH','QML_IMPORT_PATH','QML2_IMPORT_PATH'):
        build_env.pop(key,None)
    subprocess.run(cmd,cwd=ROOT,env=build_env,check=True)
    analysis=build_root/'work'/kind/name/'Analysis-00.toc'
    if 'CodexPrimaryRuntime' in analysis.read_text(encoding='utf-8'):
        raise RuntimeError('构建意外包含开发工具依赖，拒绝交付')
    folder=build_root/'frozen'/name
    if not desktop:shutil.copy2(ROOT/'dghub/manifest.json',folder/'manifest.json')
    docs=folder/'说明';docs.mkdir(exist_ok=True)
    if desktop:
        # PyInstaller collects optional Qt QML modules even when the application does not use them.
        qt_dir = folder / '_internal/PySide6'
        for asset in qt_dir.rglob('*'):
            if asset.is_file() and is_unused_desktop_qt_asset(asset.relative_to(folder).as_posix()):
                asset.unlink()
        stage_desktop_materials(folder)
    else:
        guide = 'DGHUB兼容包说明.md'
        shutil.copy2(ROOT / 'docs/qt_ui' / guide, docs / guide)
    (docs/'雷霆2.0_模型选择指南.md').write_text(model_guide(),encoding='utf-8')
    shutil.copy2(ROOT/'requirements-build.lock.txt',docs/'构建依赖锁定.txt')
    shutil.copy2(ROOT/'runtime/relay/package-lock.json',docs/'Node依赖锁定.json') if desktop else None
    licenses=folder/'第三方许可';licenses.mkdir(exist_ok=True)
    if desktop:shutil.copy2(ROOT/'squad_v2/qml/assets/fonts/OFL.txt',licenses/'NotoSansSC_OFL.txt')
    for dist in metadata.distributions():
        for f in dist.files or []:
            if any(word in str(f).lower() for word in ('license','copying','notice')) and not str(f).endswith('.py'):
                src=Path(dist.locate_file(f))
                if src.is_file():
                    dest=licenses/(dist.metadata['Name']+'_'+str(f).replace('/','_').replace('\\','_'))
                    shutil.copy2(src,dest)
    hashes=[]
    for p in sorted(folder.rglob('*')):
        if p.is_file():hashes.append(dict(path=p.relative_to(folder).as_posix(),size=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
    (folder/'文件校验.json').write_text(json.dumps(hashes,ensure_ascii=False,indent=2),encoding='utf-8')
    report=dict(kind=kind,version=VERSION,files=len(hashes),uncompressed_bytes=sum(h['size'] for h in hashes),python=sys.version,node=subprocess.check_output([str(ROOT/'runtime/node/node.exe'),'--version'],text=True).strip() if desktop else None)
    return folder,report

def main():
    p=argparse.ArgumentParser();p.add_argument('--kind',choices=['desktop','dghub','both'],default='both');p.add_argument('--zip',action='store_true');p.add_argument('--build-root',type=Path);p.add_argument('--report-dir',type=Path);a=p.parse_args()
    if a.zip: raise ValueError('请使用隔离打包脚本；禁止写入旧 release 路径')
    if not a.build_root or not a.report_dir: raise ValueError('必须显式指定隔离构建和报告目录')
    results=[]
    for kind in (('desktop','dghub') if a.kind=='both' else (a.kind,)):
        folder,result=build(kind,a.build_root)
        if a.zip:
            release=ROOT/'release';release.mkdir(exist_ok=True)
            destination=release/f'{folder.name}_{VERSION}_win-x64.zip'
            if destination.exists():raise FileExistsError('保留已有交付包：'+str(destination))
            with zipfile.ZipFile(destination,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
                for f in folder.rglob('*'):
                    if f.is_file():z.write(f,f.relative_to(folder) if kind=='dghub' else Path(folder.name)/f.relative_to(folder))
            result['zip']=str(destination);result['compressed_bytes']=destination.stat().st_size
        results.append(result)
    output=a.report_dir or ROOT/'reports/v2_build';output.mkdir(parents=True,exist_ok=True)
    (output/'package_sizes.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')

if __name__=='__main__':main()

