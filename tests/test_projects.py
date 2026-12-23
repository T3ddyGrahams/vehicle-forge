import tempfile,unittest,sys,struct
from unittest.mock import patch
import project
from project import Path,save,new,export,load,unpack
sys.path.insert(0,str(project.ROOT))
from vehicle_runtime import library

class LocalPackages(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home=Path(tmp.name)
        self.home=home
        (home/"Projects").mkdir()
        (home/"Installed").mkdir()
        for mod in (project,library):
            stub=patch.multiple(mod,HOME=home,LIB=home/"Installed")
            stub.start()
            self.addCleanup(stub.stop)
        (home/"reference-v1.json").write_text(__import__("json").dumps({"stock":["%016x"%i for i in range(327)]}))

    def test_exchange(self):
        src=self.home/"example.gltf"
        (self.home/"geom.bin").write_bytes(struct.pack("<fff",0,0,0))
        (self.home/"stock.zft").write_bytes(b"private")
        nodes=[dict(name=k) for k in ("lf","rf","lr","rr")]
        save(src,dict(asset=dict(version="2.0"),nodes=nodes,materials=[{}],
                      buffers=[dict(uri="geom.bin",byteLength=12)]))
        p=new(src)
        p["license"]="Synthetic fixture"
        p["config"]["wheels"]={n["name"]:dict(node=n["name"],point=[0]*3) for n in nodes}
        output=self.home/"example.vadd"
        export(p,output)
        with project.zipfile.ZipFile(output) as z:
            self.assertEqual(set(z.namelist()),{"vehicle.json","assets/geom.bin","assets/example.gltf"})
        recovered=load(unpack(output))
        self.assertTrue(Path(recovered["source"]).exists())
        self.assertEqual(recovered["model"],"example")

    def test_index_replace_failure_restores_both_files(self):
        index = self.home/"addons.tsv"
        catalog = self.home/"catalog.json"
        index.write_text("old index")
        catalog.write_text("old catalog")
        replace = Path.replace

        def fail_index(source, target):
            if target == index:
                raise PermissionError("locked index")
            return replace(source, target)

        with patch.object(Path, "replace", fail_index):
            with self.assertRaises(PermissionError):
                library.refresh()
        self.assertEqual(index.read_text(), "old index")
        self.assertEqual(catalog.read_text(), "old catalog")

    @unittest.skipUnless(__import__("os").name == "nt", "Windows junction")
    def test_reparse_profile_is_rejected(self):
        import subprocess
        target = self.home/"Installed"
        link = self.home/"linked"
        subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
                       check=True, capture_output=True)
        try:
            with self.assertRaisesRegex(ValueError, "Linked vehicle package"):
                library.ordinary_path(link/"absent.json", missing=True)
        finally:
            link.rmdir()

    @patch("native_preflight.check_package")
    def test_library(self, verify):
        root=self.home/"build"
        root.mkdir()
        files={}
        for k in ("_vehicleinfostr.zmt",".zft","_mid.zft","_hi.zft","startup.body"):
            name="test"+k if k!="startup.body" else k
            (root/name).write_bytes(b"fixture")
            files[name]=project.digest(root/name)
        item=dict(build="1.0.2.1",version=1,donor="phoenix",
                  componentCatalog=dict(profile="phoenix",binding="startup",variants=1),
                  modelId="test",modelHash=project.model_hash("test"),startupBody=files.pop("startup.body"),
                  files=files,identity=dict(manufacturer="Example",name="A",version="1.0.0"))
        save(root/"package.json",item)
        library.publish("test",root)
        other=self.home/"second"
        (other/"Installed").mkdir(parents=True)
        library.publish("test",self.home/"Installed/test",other)
        self.assertEqual(list(library.discover(other)),[item])
        self.assertEqual((self.home/"addons.tsv").read_bytes(),(other/"addons.tsv").read_bytes())
        item["identity"]["version"]="2.0.0"
        save(root/"package.json",item)
        library.publish("test",root)
        self.assertEqual(library.refresh()[0]["identity"]["version"],"2.0.0")
        item["identity"]["version"]="3.0.0"
        save(root/"package.json",item)
        verify.side_effect=ValueError("Invalid bind transform")
        with self.assertRaisesRegex(ValueError,"Invalid bind transform"):
            library.publish("test",root)
        self.assertEqual(library.refresh()[0]["identity"]["version"],"2.0.0")
        verify.side_effect=None
        (root/"test.zft").write_bytes(b"invalid")
        with self.assertRaises(ValueError):library.publish("test",root)
        self.assertEqual(len(library.refresh()),1)
        library.publish("test")
        self.assertEqual(library.refresh(),[])
        self.assertEqual(library.refresh(other)[0]["identity"]["version"],"1.0.0")

if __name__=="__main__":unittest.main()
