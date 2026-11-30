// The servewell theme. `astryx experimental theme editor` wrote this file once and never changes it again.
// The checked settings live in servewell.settings.json and the generated servewell.settings.ts;
// change them with `astryx experimental theme editor set servewell ...`. Add your own changes below: they win over the settings.
import {defineTheme} from '@astryxdesign/core/theme';
import {servewellSettings} from './servewell.settings';

export const servewellTheme = defineTheme({
  extends: servewellSettings,
  name: 'servewell',
});
