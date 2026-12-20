# 玩伴图谱玩家端 Android App

`mobile/` 是用户端 Android 应用工程。它用 Capacitor 将现有玩家端 `/` 包装成手机 App；管理员端不打包进手机应用，继续使用电脑浏览器打开 `/admin`。

## 直接安装方式

如果手机浏览器支持 PWA，打开部署后的玩家端 `/`，选择“安装应用”或“添加到主屏幕”即可。它使用仓库中的玩家端清单和图标，不会显示管理员入口。

## 生成 Android APK

本工程需要 Node.js、Android Studio、Android SDK 和 JDK 17。首次构建：

```powershell
cd mobile
npm install
$env:PLAYMATE_MOBILE_SERVER_URL = "https://你的服务器域名/"
npx cap add android
npx cap sync android
npx cap open android
```

然后在 Android Studio 中选择 `Build > Build App Bundle(s) / APK(s) > Build APK(s)`。如果只是本机局域网演示，先让后端监听局域网地址：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\start-local.ps1 -BindAddress 0.0.0.0 -Port 8010
```

再把 `PLAYMATE_MOBILE_SERVER_URL` 设置为电脑的局域网地址，例如 `http://192.168.1.20:8010`。手机和电脑必须连接同一网络，Windows 防火墙也要允许该端口。正式发布应使用 HTTPS 域名，不要把 `127.0.0.1` 写入手机配置，因为它指向手机本身。

App 只加载玩家端页面；管理员权限仍由后端接口校验，管理员继续在电脑端 `/admin` 登录和处理举报、帖子状态、人工推流。

面向普通用户分发时，不能使用局域网地址，请传入实际部署的公网服务器地址运行：

```powershell
.\build-player-apk.ps1 -ServerUrl "https://你的服务器域名" -BuildType debug
```

公网部署和持久化数据库要求见 [PRODUCTION.md](PRODUCTION.md)。

本项目的 `android/` 工程和 Gradle Wrapper 已生成。命令行构建 Debug APK：

```powershell
$env:JAVA_HOME = "C:\Program Files\Android\Android Studio\jbr"
$env:ANDROID_HOME = "$env:LOCALAPPDATA\Android\Sdk"
cd mobile\android
.\gradlew.bat assembleDebug
```

APK 输出到 `mobile/android/app/build/outputs/apk/debug/app-debug.apk`。构建产物不提交到 Git，避免把二进制文件和 Gradle 缓存放进仓库。
