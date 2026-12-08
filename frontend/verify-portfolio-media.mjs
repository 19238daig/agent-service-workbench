import { chromium } from '@playwright/test';
import { readFile, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const root = '../.local/portfolio';const recording = JSON.parse(await readFile(`${root}/recording.json`, 'utf8'));
const browser = await chromium.launch({ channel: 'msedge', headless: true, args: ['--disable-gpu'] });
const report = { passed: false, files_unmodified: true, validation_playback_rate_only: 16, clips: [] };
try {
  for (const clip of recording.clips) {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    try {
      await page.goto(pathToFileURL(resolve(root, clip.file)).href);
      await page.waitForFunction(() => document.querySelector('video')?.readyState >= 2);
      const result = await page.locator('video').evaluate(async video => {
        const duration = video.duration;video.muted = true;video.playbackRate = 16;
        await new Promise((resolve, reject) => {
          const timer = setTimeout(() => reject(new Error('Playback validation deadline')), 90000);
          video.addEventListener('ended', () => { clearTimeout(timer);resolve(); }, { once: true });
          video.addEventListener('error', () => { clearTimeout(timer);reject(new Error('Media decode failed')); }, { once: true });
          video.play().catch(reject);
        });
        return { duration_seconds: duration, width: video.videoWidth, height: video.videoHeight, reached_end: video.ended, error: video.error?.code ?? null };
      });
      report.clips.push({ file: clip.file, ...result });
      if (!result.reached_end || result.error) throw new Error('Incomplete media validation');
      await page.screenshot({ path: `${root}/${clip.id}-playback-review.png` });
    } finally { await page.close(); }
  }
  report.passed = report.clips.length === 5;
} finally {
  await browser.close();await writeFile(`${root}/video-qa.json`, JSON.stringify(report, null, 2));
}
console.log(JSON.stringify({ playable_clips: report.clips.length, passed: report.passed, file_speed_changed: false }));
