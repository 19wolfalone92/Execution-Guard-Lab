"""Prepare immutable CP69 candidate from bundled release tar; instrument local entry only."""
import pathlib,tarfile,hashlib,shutil,sys,zipfile,subprocess
HERE=pathlib.Path(__file__).resolve().parent
P=HERE/'baseline'; EXPECTED='974ea5b1cd5fc7cdb064499560f39f03c60a819b0987916aad9102ad077abe86'
def prepare():
 p=P/'candidate.tar.gz'
 if '--from-build' in sys.argv:
  # CI checkout: package built by existing native-sites job must match pinned CP69 bytes.
  sites=HERE.parents[1];repo=sites.parent;P.mkdir(exist_ok=True)
  shutil.copyfile(sites/'.evidence/SITE-RELEASE.tar.gz',p)
  (P/'source').symlink_to(repo,target_is_directory=True)
 assert hashlib.sha256(p.read_bytes()).hexdigest()==EXPECTED
 with tarfile.open(p) as z:z.extractall(P/'unpacked',filter='data')
 if '--from-build' not in sys.argv:
  src=P/'source.zip';assert hashlib.sha256(src.read_bytes()).hexdigest()=='da53940030f243d880f2c798658e72a068863db56992d1bfc75efcba20fcb11a'
  with zipfile.ZipFile(src) as z:z.extractall(P/'source')
  d=P/'source'; subprocess.run(['git','-C',str(d),'init','-q'],check=True);subprocess.run(['git','-C',str(d),'add','-f','.'],check=True);assert subprocess.check_output(['git','-C',str(d),'write-tree']).decode().strip()=='27f4ed50fffc2689265eb331d1c5315bb5f991dd'
 server=P/'unpacked/dist/server'; s=(server/'index.js').read_text();old='import xt from"./kernel.wasm";';assert s.count(old)==1;s=s.replace(old,'import {readFileSync as cp71Read} from "node:fs"; const xt=new WebAssembly.Module(cp71Read(new URL("./kernel.wasm",import.meta.url)));')
 old='let l=t.lab_call(c,o.length),d=t.lab_length();';assert s.count(old)==1;s=s.replace(old,'globalThis.cp71Enter?.();let l=t.lab_call(c,o.length);globalThis.cp71Leave?.();let d=t.lab_length();')
 (HERE/'candidate-local.mjs').write_text(s);shutil.copyfile(server/'kernel.wasm',HERE/'kernel.wasm')
 print('verified CP69 artifact, source tree, local instrumentation')
if __name__=='__main__':prepare()
