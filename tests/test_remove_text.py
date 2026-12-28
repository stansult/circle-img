"""End-to-end contracts for vector emblem extraction and optional SVG output."""
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from PIL import Image
import resvg_py

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'tests/fixtures/emblem-wordmark.svg'
CONNECTED = ROOT / 'tests/fixtures/connected-wordmark.svg'
LIVE = '<circle fill="#884422" cx="40" cy="40" r="30"/><text x="90" y="50">Sample</text>'
STACKED = ('<path d="M10 90H30V96H23V114H17V96H10Z '
           'M40 90H60V96H53V114H47V96H40Z M70 90H90V96H83V114H77V96H70Z"/>'
           '<g transform="translate(20 10)"><circle cx="30" cy="30" r="30" fill="red"/></g>')


def raster(path, width):
    data = resvg_py.svg_to_bytes(svg_path=str(path), width=width, dpi=96)
    with Image.open(io.BytesIO(data)) as im:
        return im.convert('RGBA')


class EmblemTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.logo = self.folder / 'logo.svg'
        self.logo.write_bytes(FIXTURE.read_bytes())

    def svg(self, name, content, view='0 0 200 80'):
        path = self.folder / name
        path.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view}">{content}</svg>')
        return path

    def cli(self, *args, success=True):
        run = subprocess.run([sys.executable, str(ROOT/'circle-img.py'), *map(str,args)],
                             cwd=self.folder, capture_output=True, text=True, timeout=35)
        self.assertEqual(run.returncode, 0 if success else 1, run.stderr)
        self.assertNotIn('Traceback', run.stderr)
        return run

    def test_fixture_geometry(self):
        image = raster(FIXTURE, 240)
        self.assertEqual(image.size, (240,80))
        self.assertEqual(image.crop((0,0,90,80)).getbbox(), (10,8,74,72))
        self.assertIsNone(image.crop((74,0,94,80)).getbbox())
        self.assertEqual(image.crop((94,0,240,80)).getbbox(), (0,20,130,60))
        self.assertEqual(image.getpixel((20,65)), (153,51,102,255))
        self.assertGreater(image.getpixel((60,12))[1], image.getpixel((20,12))[1])
        self.assertEqual(raster(self.svg('stack.svg',STACKED,'0 0 100 120'),100).getbbox(),
                         (10,10,90,114))

    def test_connected_wordmark(self):
        # Independently check the two-part emblem, clear gap and continuous word.
        image = raster(CONNECTED, 256)
        self.assertEqual(image.size, (256, 80))
        self.assertEqual(image.crop((0,0,88,80)).getbbox(), (8,8,72,72))
        self.assertIsNone(image.crop((72,0,88,80)).getbbox())
        word = image.crop((88,16,240,56)).getchannel('A')
        self.assertEqual(word.getbbox(), (0,0,152,40))
        self.assertTrue(all(word.getprojection()[0]))
        self.assertEqual(word.crop((0,36,152,40)).getextrema(), (255,255))
        root = ET.parse(CONNECTED).getroot()
        self.assertEqual([e.tag.split('}')[-1] for e in root], ['path','circle','path'])
        self.assertEqual(image.getpixel((50,50)), (17,105,87,255))

        self.cli('-i', CONNECTED, '-o', 'symbol.png', '--remove-text', '--keep-svg',
                 '-b', 'transparent')
        vector = self.folder/'symbol.svg'
        self.assertEqual(raster(vector, 64).tobytes(), image.crop((8,8,72,72)).tobytes())
        self.assertEqual(len(ET.parse(vector).findall('.//{*}path')), 1)
        with Image.open(self.folder/'symbol.png') as png:
            expected = raster(vector, 1024)
            actual = png.crop(png.getbbox())
            self.assertEqual(actual.size, expected.size)
            self.assertEqual(actual.tobytes(), expected.tobytes())

    def test_connected_decorations_are_not_lettering(self):
        # Each decoration is one wide path, clearly separated from a compact mark.
        bar = 'M88 20H240V60H88Z'
        # Irregular spacing alone and changing stroke count alone are insufficient.
        comb = 'M88 52H240V60H88Z ' + ' '.join(
            f'M{x} 52V20h8v32Z' for x in (88,108,120,136,164,178,196,220,232))
        steps = 'M88 52H240V60H88Z ' + ' '.join(
            f'M{x} 52V{y}h8V52Z' for x,y in zip(range(88,240,18), (20,)*7+(30,40)))
        chain = 'M88 20H238V60H88Z ' + ' '.join(
            f'M{x} 28h14v24h-14Z' for x in range(96,238,30))
        sources = []
        for name, path in [('bar',bar), ('comb',comb), ('steps',steps), ('chain',chain)]:
            source = self.svg(name+'.svg', '<circle cx="40" cy="40" r="32"/>'
                              f'<path fill-rule="evenodd" d="{path}"/>', '0 0 256 80')
            shape = raster(source, 256).crop((88,20,240,60))
            self.assertEqual(shape.getbbox(), (0,0,150 if name == 'chain' else 152,40))
            self.assertTrue(all(shape.crop(shape.getbbox()).getprojection()[0]))
            sources.append(source)
        run = self.cli('-i', *sources, '--remove-text', '--keep-svg', success=False)
        for source in sources:
            self.assertIn(f'{source}: cannot separate', run.stderr)
            for suffix in ('-circle.png', '-circle.svg'):
                self.assertFalse((self.folder/(source.stem+suffix)).exists())

    def test_outlines_and_kept_vector(self):
        self.cli('-i',self.logo,'--remove-text','--keep-svg','--preview','--margin',12,
                 '--min-size',1600,'-b','white')
        vector = self.folder/'logo-circle.svg'
        root = ET.parse(vector).getroot()
        self.assertEqual(len(root.findall('.//{*}path')),2)
        self.assertIsNotNone(root.find('.//{*}linearGradient'))
        self.assertIsNone(root.find('.//{*}image'))
        emblem = raster(vector, 256)
        self.assertEqual(emblem.size,(256,256))
        self.assertEqual(emblem.getbbox(), (0,0,256,256))
        self.assertEqual(emblem.getpixel((20,240)),(153,51,102,255))
        self.assertEqual(emblem.getpixel((1,90))[3],0)
        with Image.open(self.folder/'logo-circle.png') as png:
            self.assertGreaterEqual(png.width,1600)
            self.assertEqual(png.getpixel((0,0))[:3],(255,255,255))
            with Image.open(self.folder/'logo-circle-preview.png') as preview:
                self.assertEqual(preview.size,png.size)
        # The one-step result must equal a separate run on the saved vector,
        # even when minimum size requires another vector render.
        self.cli('-i',vector,'--margin',12,'--min-size',1600,'-b','white','-o','again.png')
        with Image.open(self.folder/'logo-circle.png') as direct, Image.open(self.folder/'again.png') as again:
            self.assertEqual(direct.size,again.size)
            self.assertEqual(direct.tobytes(),again.tobytes())
        self.assertEqual(self.logo.read_bytes(),FIXTURE.read_bytes())

    def test_live_and_combined_paths(self):
        live = self.svg('live.SVG', LIVE)
        stacked = self.svg('stacked.svg', STACKED, '0 0 100 120')
        self.cli('-i',live,'--remove-text','-b','transparent')
        self.assertFalse((self.folder/'live-circle.svg').exists())
        with Image.open(self.folder/'live-circle.png') as png:
            self.assertGreaterEqual(png.width,1024)
            self.assertEqual(png.getpixel((png.width//2,png.height//2)),(136,68,34,255))
        folder = self.folder/'results'
        folder.mkdir()
        self.cli('-i',live,stacked,'--remove-text','--keep-svg','-o',folder)
        for name in ('live','stacked'):
            self.assertTrue((folder/(name+'.png')).exists())
            vector = folder/(name+'.svg')
            self.assertIsNone(ET.parse(vector).find('.//{*}text'))
            self.assertIsNone(ET.parse(vector).find('.//{*}path'))
            self.assertEqual(raster(vector,200).getbbox(),(0,0,200,200))

    def test_ambiguous_and_invalid_batch(self):
        pair = self.svg('pair.svg','<circle cx="35" cy="40" r="30"/><circle cx="160" cy="40" r="30"/>')
        word = self.svg('word.svg','<text x="5" y="45">Only text</text>')
        bad = self.svg('bad.svg','<path')
        png = self.folder/'raster.png'
        Image.new('RGB',(10,10),'red').save(png)
        run = self.cli('-i',pair,word,bad,png,self.logo,'--remove-text','--keep-svg',success=False)
        for source in (pair,word,bad,png):
            self.assertIn(str(source),run.stderr)
            for suffix in ('-circle.svg','-circle.png'):
                self.assertFalse((self.folder/(source.stem+suffix)).exists())
        self.assertIn('cannot separate',run.stderr)
        self.assertIn('SVG input',run.stderr)
        self.assertTrue((self.folder/'logo-circle.png').exists())

    def test_mixed_live_and_outlined_lettering(self):
        # A live tagline must not leave the outlined name attached to the mark.
        source = self.folder/'mixed.svg'
        source.write_text(FIXTURE.read_text().replace('</svg>', '<text x="95" y="74">Tagline</text></svg>'))
        self.cli('-i',source,'--remove-text','--keep-svg')
        result = self.folder/'mixed-circle.svg'
        self.assertEqual(len(ET.parse(result).findall('.//{*}path')),2)
        self.assertEqual(raster(result,128).size,(128,128))

    def test_no_guess_for_inseparable_art_or_repeated_symbols(self):
        merged = self.svg('merged.svg','<path d="M0 0H60V60H0Z M80 10H180V40H80Z"/>')
        repeated = self.svg('repeated.svg','<circle cx="36" cy="40" r="32"/>'
                            '<circle cx="100" cy="40" r="12"/><circle cx="130" cy="40" r="12"/>'
                            '<circle cx="160" cy="40" r="12"/>')
        run = self.cli('-i',merged,repeated,'--remove-text','--keep-svg',success=False)
        for source in (merged,repeated):
            self.assertIn(str(source),run.stderr)
            self.assertFalse((self.folder/(source.stem+'-circle.svg')).exists())
            self.assertFalse((self.folder/(source.stem+'-circle.png')).exists())

    def test_two_lines_and_transformed_mark_on_right(self):
        # One path per word. The other two paths form one disconnected mark.
        lines = ('<path d="M0 12H20V17H13V32H7V17H0Z M25 12H45V17H38V32H32V17H25Z '
                 'M50 12H70V17H63V32H57V17H50Z M75 12H95V17H88V32H82V17H75Z"/>'
                 '<path d="M0 40H12V50H0Z M18 40H30V50H18Z M36 40H48V50H36Z"/>')
        mark = '<g transform="translate(110 2)"><path d="M0 0H60L0 50Z"/><path d="M60 12V60H10Z"/></g>'
        source = self.svg('right.svg',lines+mark,'0 0 180 64')
        self.assertEqual(raster(source,180).getbbox(),(0,2,170,62))
        self.cli('-i',source,'--remove-text','--keep-svg')
        vector = self.folder/'right-circle.svg'
        self.assertEqual(len(ET.parse(vector).findall('.//{*}path')),2)
        self.assertEqual(raster(vector,60).tobytes(),raster(source,180).crop((110,2,170,62)).tobytes())

    def test_options_and_protection(self):
        self.assertIn('requires --remove-text',self.cli('-i',self.logo,'--keep-svg',success=False).stderr)
        flags = ['--remove-text','--keep-svg']
        error = self.cli('-i',self.logo,*flags,'-o','logo.png','-O',success=False).stderr
        self.assertIn('--keep-svg cannot replace the input', error)
        self.assertIn('logo.svg', error)
        self.assertIn('-o logo-icon.png', error)
        self.assertIn('omit --keep-svg', error)
        self.assertFalse((self.folder/'logo.png').exists())
        self.assertEqual(self.logo.read_bytes(), FIXTURE.read_bytes())
        saved = self.folder/'custom.svg'
        saved.write_text('keep')
        self.assertIn('output exists',self.cli('-i',self.logo,*flags,'-o','custom.png',success=False).stderr)
        self.assertEqual(saved.read_text(),'keep')
        self.assertFalse((self.folder/'custom.png').exists())
        self.cli('-i',self.logo,*flags,'-o','custom.png','-O')
        self.assertEqual(raster(saved,100).size,(100,100))
        self.assertEqual(self.logo.read_bytes(),FIXTURE.read_bytes())
