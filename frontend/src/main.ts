import { createApp } from 'vue'
import { createPinia } from 'pinia'
import { RouterView } from 'vue-router'
import { Button, Dialog, Switch } from 'tdesign-vue-next'
import 'tdesign-vue-next/es/style/index.css'
import './styles/tokens.css'
import './styles/account.css'
import './styles/workspace.css'
import './styles/chat.css'
import './styles/variants.css'
import './styles/responsive.css'
import './styles/live-workspace.css'
import './styles/document-processing.css'
import './styles/capabilities.css'
import './styles/main-chain-frame.css'
import './styles/services-capabilities.css'
import './styles/telemetry.css'
import { router } from './router'
import { watchIdentity } from './api/auth'
import { watchAlerts } from './api/telemetry'

createApp(RouterView).use(createPinia()).use(router).component('t-button', Button).component('t-dialog', Dialog).component('t-switch', Switch).mount('#app')
watchIdentity()
watchAlerts()
