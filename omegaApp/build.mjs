import { build } from 'esbuild';
import { copyFile, mkdir } from 'node:fs/promises';

await mkdir('static/vendor', { recursive: true });
await copyFile('node_modules/chart.js/dist/chart.umd.js', 'static/vendor/chart.umd.js');
for (const [source, target] of [
    ['chart.js/LICENSE.md', 'chart-license.txt'], ['three/LICENSE', 'three-license.txt'],
    ['@kurkle/color/LICENSE.md', 'color-license.txt'],
]) {
    await copyFile('node_modules/' + source, 'static/vendor/' + target);
}
await build({
    entryPoints: ['static/js/features/chat/animation/RobotAnimator.js'],
    outfile: 'static/vendor/robot.js',
    format: 'esm', bundle: true, minify: true, legalComments: 'eof',
});
