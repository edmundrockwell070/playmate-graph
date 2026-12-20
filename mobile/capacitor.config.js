const serverUrl = process.env.PLAYMATE_MOBILE_SERVER_URL || 'http://10.0.2.2:8010';

module.exports = {
  appId: 'com.playmate.graph.player',
  appName: '玩伴图谱玩家端',
  webDir: 'www',
  server: {
    url: serverUrl,
    cleartext: serverUrl.startsWith('http://'),
    androidScheme: serverUrl.startsWith('https://') ? 'https' : 'http',
  },
  android: {
    allowMixedContent: false,
  },
};
