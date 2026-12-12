"""SVG minimum size grows vector content; raster and fixed masks keep padding."""
import io
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from PIL import Image
from types import SimpleNamespace
from unittest.mock import patch
from test_edge_background import ROOT, load

app=load('svg_min_app',ROOT/'circle-img.py')

FIXTURE=ROOT/'tests/fixtures/layered-vector.svg'

class SVGMinimumTests(unittest.TestCase):
    def cli(self,source,output,*options):
        run=subprocess.run([sys.executable,str(ROOT/'circle-img.py'),'-i',str(source),
                            '-o',str(output),'-b','transparent',*map(str,options)],
                           capture_output=True,text=True,timeout=30)
        self.assertEqual(run.returncode,0,run.stderr)
        with Image.open(output) as image:
            return image.copy(),run

    def test_fitted_minimum_and_fixed_margin(self):
        with tempfile.TemporaryDirectory() as directory:
            for layers,margin in ((1,0),(1,30),(2,0),(2,30)):
                with self.subTest(layers=layers,margin=margin):
                    output=Path(directory)/f'{layers}-{margin}.png'
                    image,run=self.cli(FIXTURE,output,'--min-size',1200,'--margin',margin,
                                       '--background-layers',layers,'-v','--preview')
                    self.assertGreaterEqual(image.width,1200)
                    self.assertLessEqual(image.width,1206)
                    self.assertEqual(image.width,image.height)
                    # Independently measure every occupied pixel corner. This
                    # detects empty padding as well as clipped content/margins.
                    alpha=image.getchannel('A'); center=image.width/2
                    farthest=0
                    for y in range(image.height):
                        row=alpha.crop((0,y,image.width,y+1)).tobytes()
                        occupied=[x for x,a in enumerate(row) if a]
                        if occupied:
                            farthest=max(farthest,*(math.hypot(x-center,yy-center)
                                for x in (occupied[0],occupied[-1]+1) for yy in (y,y+1)))
                    clearance=center-farthest
                    self.assertGreaterEqual(clearance,margin-1e-6)
                    self.assertLess(clearance,margin+2)
                    self.assertIn('Rerendering SVG',run.stderr)
                    with Image.open(output.with_name(output.stem+'-preview.png')) as preview:
                        self.assertEqual(preview.size,image.size)

    def test_rerendered_pixels_and_repeated_detection(self):
        args=SimpleNamespace(min_size=600,margin=15,source_background=None,
                             background_layers=2,tolerance=8)
        image,_=app.load_image(FIXTURE)
        report=app.Reporter(stdout=io.StringIO(),stderr=io.StringIO())
        artwork,bg=app.detect_artwork(image,None,args,report)
        with patch.object(app,'load_svg',wraps=app.load_svg) as render_svg, \
             patch.object(app,'detect_artwork',wraps=app.detect_artwork) as detect, \
             patch.object(Image.Image,'resize',side_effect=AssertionError('bitmap enlargement')):
            enlarged,actual,color=app.grow_svg(FIXTURE,image,artwork,bg,args,report)
        self.assertGreater(render_svg.call_count,0)
        self.assertEqual(detect.call_count,render_svg.call_count)
        self.assertGreater(max(enlarged.size),max(image.size))
        reference,_=app.load_svg(FIXTURE,max(enlarged.size))
        expected,expected_color=app.detect_artwork(reference,None,args,report)
        self.assertEqual(enlarged.tobytes(),reference.tobytes())
        self.assertEqual(actual.tobytes(),expected.tobytes())
        self.assertEqual(color,expected_color)
        self.assertGreaterEqual(app.layout(actual,15,0)[1],600)

    def test_no_shrinking_and_margin_already_meets_minimum(self):
        with tempfile.TemporaryDirectory() as directory:
            folder=Path(directory)
            baseline,_=self.cli(FIXTURE,folder/'base.png','--min-size',0)
            smaller,run=self.cli(FIXTURE,folder/'small.png','--min-size',256,'-v')
            self.assertEqual(baseline.tobytes(),smaller.tobytes())
            self.assertNotIn('Rerendering SVG',run.stderr)
            baseline,_=self.cli(FIXTURE,folder/'margin-base.png','--min-size',0,'--margin',200)
            requested,run=self.cli(FIXTURE,folder/'margin.png','--min-size',1200,'--margin',200,'-v')
            self.assertEqual(baseline.size,requested.size)
            self.assertEqual(baseline.tobytes(),requested.tobytes())
            self.assertNotIn('Rerendering SVG',run.stderr)

    def test_raster_pixels_and_fixed_svg_mask_remain_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            folder=Path(directory); source=folder/'small.png'
            Image.new('RGBA',(20,10),(25,50,75,128)).save(source)
            result,_=self.cli(source,folder/'raster.png','--min-size',1200)
            self.assertEqual(result.size,(1200,1200))
            self.assertEqual(result.getchannel('A').getbbox(),(590,595,610,605))
            self.assertEqual(result.getpixel((600,600)),(25,50,75,128))
            mask=folder/'mask.png'; Image.new('L',(1024,1024),255).save(mask)
            baseline,_=self.cli(FIXTURE,folder/'baseline.png','--mask',mask,'--min-size',0)
            padded,run=self.cli(FIXTURE,folder/'masked.png','--mask',mask,'--min-size',1200,'-v')
            self.assertEqual(padded.size,(1200,1200))
            self.assertEqual(baseline.crop(baseline.getchannel('A').getbbox()).tobytes(),
                             padded.crop(padded.getchannel('A').getbbox()).tobytes())
            self.assertNotIn('Rerendering SVG',run.stderr)

if __name__=='__main__':
    unittest.main()
