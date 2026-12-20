# 面向普通用户的线上 App

最终 App 不能依赖开发者电脑。需要把项目后端部署到手机可访问的公网服务器地址（推荐 HTTPS 域名）；用户手机 App 访问该地址，管理员在电脑浏览器访问 `https://你的服务器域名/admin`。

后端正式部署建议使用 HTTPS、持久化磁盘保存社交数据（`data/app.db`）、随机的 `PLAYMATE_JWT_SECRET`，并配置 `PLAYMATE_ADMIN_USERNAMES`。演示阶段可使用公网 HTTP 地址，但 `127.0.0.1`、局域网地址和 `10.0.2.2` 不能用于普通用户分发。

## 构建用户 APK

```powershell
cd mobile
npm install
.\build-player-apk.ps1 -ServerUrl "https://你的服务器域名" -BuildType debug
```

APK 输出到 `mobile/android/app/build/outputs/apk/debug/app-debug.apk`。正式发布需要配置签名密钥并构建 release 版本。
