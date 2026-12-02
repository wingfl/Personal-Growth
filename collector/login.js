// 登录一次：用真实的 Edge 浏览器（不是自动化窗口）打开招聘站点，人工登录后 cookie 留在配置目录。
// 用法：node login.js [--profile ../data/browser-profile] [--seconds 600] [--url https://www.zhipin.com/]
// 说明：这里不接管页面、不加自动化参数，验证码和登录按正常浏览器行为走；窗口关掉即保存。
const fs = require("fs");
const path = require("path");
const { spawn } = require("child_process");
const { findEdge } = require("./lib/browser.js");

function arg(name, fallback) {
  const i = process.argv.indexOf(`--${name}`);
  return i > -1 && process.argv[i + 1] ? process.argv[i + 1] : fallback;
}

const profile = path.resolve(arg("profile", path.join(__dirname, "..", "data", "browser-profile")));
const seconds = Number(arg("seconds", "600"));
const url = arg("url", "https://www.zhipin.com/");
fs.mkdirSync(profile, { recursive: true });

const executable = process.env.EDGE_PATH || findEdge();
console.log("配置目录：", profile);
console.log("1) 在弹出的浏览器里点一次「点击按钮进行验证」；");
console.log("2) 然后登录 BOSS（如需），跳到首页即算成功；");
console.log("3) 关掉浏览器窗口，登录态就留在上面这个目录里。");
console.log(`（最多等待 ${seconds} 秒，超时也会保存已产生的 cookie）`);

const child = spawn(executable, [
  `--user-data-dir=${profile}`,
  "--profile-directory=Default",
  "--no-first-run",
  "--no-default-browser-check",
  "--disable-features=Translate",
  url,
], { detached: false, stdio: "ignore" });

const killTimer = setTimeout(() => {
  console.log("等待超时，关闭浏览器（已产生的登录态仍然保存）。");
  try { child.kill(); } catch (_) { /* 已退出 */ }
}, seconds * 1000);

child.on("exit", () => {
  clearTimeout(killTimer);
  console.log("浏览器已关闭，登录态已保存到：", profile);
  console.log("下一步：node run.js --platform boss --show --since-days 30");
});
