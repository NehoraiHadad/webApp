import { build } from 'esbuild';
import { copyFile, mkdir } from 'node:fs/promises';

await mkdir('static/vendor', { recursive: true });
await copyFile('node_modules/chart.js/dist/chart.umd.js', 'static/vendor/chart.umd.js');
for (const [source, target] of [
    ['chart.js/LICENSE.md', 'chart-license.txt'], ['three/LICENSE', 'three-license.txt'],
    ['@kurkle/color/LICENSE.md', 'color-license.txt'],
    ['@fontsource-variable/heebo/LICENSE', 'heebo-license.txt'],
]) {
    await copyFile('node_modules/' + source, 'static/vendor/' + target);
}
await build({
    entryPoints: ['static/js/features/chat/animation/RobotAnimator.js'],
    outfile: 'static/vendor/robot.js',
    format: 'esm', bundle: true, minify: true, legalComments: 'eof',
});

await build({
    entryPoints: ['node_modules/@fontsource-variable/heebo/index.css'],
    outfile: 'static/vendor/heebo.css',
    loader: { '.woff2': 'dataurl' },
    bundle: true, minify: true,
});
