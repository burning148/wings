/// <reference lib="dom" />
import { expect, test } from "@playwright/test";

test("小翅转头、捂眼、偷看和回正时持续运动并平稳停下", async ({ page }) => {
  await page.setViewportSize({ width: 1145, height: 1261 });
  await page.emulateMedia({ reducedMotion: "no-preference", colorScheme: "light" });
  await page.route("**/api/v1/auth/me", route => route.fulfill({ status: 401, json: {} }));
  // 固定动画步长，避免录屏或测试机负载改变采样点。
  await page.addInitScript(() => {
    const frame = window.requestAnimationFrame.bind(window);
    let now = 0;
    window.requestAnimationFrame = callback => frame(() => callback(now));
    document.addEventListener("owl-step", () => { now += 40; });
  });
  await page.goto("/?owl-demo");
  const canvas = page.locator(".owl-stage canvas[data-ready=true]");
  await expect(canvas).toBeVisible();
  const account = page.getByTestId("staff-account-input");
  const password = page.getByTestId("staff-password-input");
  const eye = page.locator(".owl-eye");
  const actions = [
    () => account.focus(), () => password.focus(), () => eye.click(),
    () => eye.click(), () => page.locator("h1").click(),
  ];
  for (const action of actions) {
    await action();
    const changes = await canvas.evaluate(async element => {
      const source = element as HTMLCanvasElement;
      const sample = document.createElement("canvas");
      sample.width = 128;
      sample.height = 112;
      const ctx = sample.getContext("2d", { willReadFrequently: true })!;
      const frames: number[] = [];
      let last: Uint8ClampedArray | undefined;
      for (let i = 0; i <= 30; i++) {
        document.dispatchEvent(new Event("owl-step"));
        await new Promise<void>(resolve => requestAnimationFrame(() => {
          // 在 WebGL 清空缓冲区前取样，只覆盖猫头鹰所在区域。
          ctx.drawImage(source, source.width * .11, 0, source.width * .49,
            source.height * .82, 0, 0, sample.width, sample.height);
          const pixels = ctx.getImageData(0, 0, sample.width, sample.height).data;
          if (last) {
            let sum = 0;
            for (let j = 0; j < pixels.length; j += 4) {
              sum += Math.abs(pixels[j + 1] - last[j + 1]);
            }
            frames.push(sum / (sample.width * sample.height));
          }
          last = pixels;
          resolve();
        }));
      }
      return frames;
    });
    const peak = Math.max(...changes);
    expect(peak).toBeGreaterThan(1);
    // 排除直接替换整张原画的情况，并检查收尾阶段没有第二次大幅跳变。
    expect(changes.filter(v => v > peak * .12).length).toBeGreaterThan(5);
    expect(Math.max(...changes.slice(-5))).toBeLessThan(peak * .25);
  }
});
