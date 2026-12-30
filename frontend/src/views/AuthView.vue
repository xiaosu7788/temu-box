<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowRight, Collection, Lock, User as UserIcon, UserFilled } from '@element-plus/icons-vue'
import { errorMessage, login, register } from '../api'
import type { User } from '../types'

const emit = defineEmits<{ authenticated: [user: User] }>()
const registerMode = ref(false)
const username = ref('')
const password = ref('')
const displayName = ref('')
const loading = ref(false)
const formError = ref('')
const formNotice = ref('')
const submitText = computed(() => registerMode.value ? '提交注册申请' : '登录工作台')

function clearFeedback() {
  formError.value = ''
  formNotice.value = ''
}

function switchMode(nextRegisterMode: boolean) {
  if (loading.value || registerMode.value === nextRegisterMode) return
  registerMode.value = nextRegisterMode
  password.value = ''
  clearFeedback()
}

async function submit() {
  if (loading.value) return
  clearFeedback()
  const normalizedUsername = username.value.trim()
  if (!normalizedUsername) {
    formError.value = '请输入用户名'
    return
  }
  if (!password.value) {
    formError.value = '请输入密码'
    return
  }
  if (normalizedUsername.length < 3 || password.value.length < 8) {
    formError.value = registerMode.value ? '用户名至少 3 位，密码至少 8 位' : '密码至少 8 位'
    return
  }
  loading.value = true
  try {
    if (registerMode.value) {
      await register(normalizedUsername, password.value, displayName.value.trim())
      registerMode.value = false
      password.value = ''
      formNotice.value = '注册申请已提交，请等待管理员审核后登录'
    } else {
      emit('authenticated', await login(normalizedUsername, password.value))
    }
  } catch (error) {
    formError.value = errorMessage(error)
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <main class="login-page">
    <span class="login-backdrop login-backdrop--one" aria-hidden="true" />
    <span class="login-backdrop login-backdrop--two" aria-hidden="true" />

    <section class="login-card" aria-labelledby="auth-title">
      <aside class="login-visual">
        <div class="login-brand">
          <span class="login-brand__mark"><el-icon><Collection /></el-icon></span>
          <div class="login-brand__copy">
            <strong>Temu-Box</strong>
            <span>Operations Console</span>
          </div>
        </div>

        <div class="login-art" aria-hidden="true">
          <span class="login-art__stars" />
          <span class="login-art__halo login-art__halo--one" />
          <span class="login-art__halo login-art__halo--two" />
          <span class="login-art__ring login-art__ring--one" />
          <span class="login-art__ring login-art__ring--two" />
          <span class="login-art__ring login-art__ring--three" />
          <span class="login-art__shard login-art__shard--one" />
          <span class="login-art__shard login-art__shard--two" />
          <span class="login-art__orb" />
          <span class="login-art__spark login-art__spark--one" />
          <span class="login-art__spark login-art__spark--two" />
          <span class="login-art__spark login-art__spark--three" />
        </div>

        <div class="login-visual__footer">
          <span>Temu-Box</span>
          <span>Internal Workspace</span>
        </div>
      </aside>

      <div class="login-panel">
        <div class="login-mobile-brand">
          <span class="login-brand__mark"><el-icon><Collection /></el-icon></span>
          <div class="login-brand__copy">
            <strong>Temu-Box</strong>
            <span>Operations Console</span>
          </div>
        </div>

        <div class="login-form-wrap">
          <div class="login-mode-switch" role="tablist" aria-label="账号操作">
            <span class="login-mode-switch__indicator" :class="{ 'is-register': registerMode }" aria-hidden="true" />
            <button type="button" role="tab" :aria-selected="!registerMode" :class="{ active: !registerMode }" @click="switchMode(false)">登录</button>
            <button type="button" role="tab" :aria-selected="registerMode" :class="{ active: registerMode }" @click="switchMode(true)">注册</button>
          </div>

          <div class="login-heading">
            <h1 id="auth-title">{{ registerMode ? '创建账号' : '登录工作台' }}</h1>
            <p>{{ registerMode ? '提交信息后，由管理员审核开通。' : '输入账号信息继续访问 Temu-Box。' }}</p>
          </div>

          <el-form class="login-form" label-position="top" @submit.prevent="submit">
            <el-form-item label="用户名">
              <el-input v-model="username" placeholder="请输入用户名" size="large" :prefix-icon="UserIcon" autocomplete="username" maxlength="80" @input="clearFeedback" />
            </el-form-item>
            <el-form-item v-if="registerMode" label="显示名称（可选）">
              <el-input v-model="displayName" placeholder="用于系统内显示" size="large" :prefix-icon="UserFilled" autocomplete="name" maxlength="120" @input="clearFeedback" />
            </el-form-item>
            <el-form-item label="密码">
              <el-input
                v-model="password"
                type="password"
                show-password
                placeholder="请输入密码"
                size="large"
                :prefix-icon="Lock"
                :autocomplete="registerMode ? 'new-password' : 'current-password'"
                @input="clearFeedback"
              />
              <span v-if="registerMode" class="login-field-hint">密码至少 8 位</span>
            </el-form-item>

            <el-alert v-if="formError" class="login-feedback" type="error" :closable="false" show-icon :title="formError" />
            <el-alert v-if="formNotice" class="login-feedback" type="success" :closable="false" show-icon :title="formNotice" />

            <el-button class="login-submit" type="primary" size="large" native-type="submit" :loading="loading">
              {{ submitText }}<el-icon v-if="!loading" class="el-icon--right"><ArrowRight /></el-icon>
            </el-button>
          </el-form>

          <p class="login-footnote">
            <el-icon><Lock /></el-icon>
            <span>{{ registerMode ? '注册后需等待管理员审核' : '仅限已审核账号登录' }}</span>
          </p>
        </div>
      </div>
    </section>
  </main>
</template>

<style scoped>
.login-page {
  position: relative;
  isolation: isolate;
  min-height: 100vh;
  min-height: 100dvh;
  display: grid;
  place-items: center;
  padding: clamp(16px, 3vw, 40px);
  overflow-x: hidden;
  background:
    radial-gradient(circle at 12% 10%, rgba(37, 99, 235, .12), transparent 28%),
    radial-gradient(circle at 88% 88%, rgba(14, 165, 233, .1), transparent 30%),
    #eef3fb;
}

.login-backdrop {
  position: fixed;
  z-index: 0;
  border-radius: 50%;
  pointer-events: none;
  filter: blur(8px);
}

.login-backdrop--one {
  top: -180px;
  left: -160px;
  width: 460px;
  height: 460px;
  background: rgba(59, 130, 246, .16);
}

.login-backdrop--two {
  right: -140px;
  bottom: -200px;
  width: 480px;
  height: 480px;
  background: rgba(6, 182, 212, .1);
}

.login-card {
  position: relative;
  z-index: 1;
  display: grid;
  grid-template-columns: minmax(0, 46%) minmax(0, 54%);
  width: min(1120px, 100%);
  min-height: 680px;
  overflow: hidden;
  background: #fff;
  border: 1px solid rgba(255, 255, 255, .76);
  border-radius: 28px;
  box-shadow: 0 36px 90px rgba(15, 23, 42, .14), 0 8px 24px rgba(15, 23, 42, .06);
  animation: login-card-in 480ms var(--tb-ease-out, ease) both;
}

.login-visual {
  position: relative;
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding: 36px;
  overflow: hidden;
  color: #fff;
  background: linear-gradient(150deg, #0a1124 0%, #10234a 52%, #173b8c 100%);
}

.login-visual::before {
  position: absolute;
  inset: 0;
  content: "";
  background-image:
    linear-gradient(rgba(148, 163, 184, .07) 1px, transparent 1px),
    linear-gradient(90deg, rgba(148, 163, 184, .07) 1px, transparent 1px);
  background-size: 40px 40px;
  mask-image: linear-gradient(to bottom, rgba(0, 0, 0, .8), transparent 86%);
  pointer-events: none;
}

.login-visual::after {
  position: absolute;
  top: -180px;
  right: -160px;
  width: 440px;
  height: 440px;
  content: "";
  background: radial-gradient(circle, rgba(59, 130, 246, .48), transparent 68%);
  pointer-events: none;
}

.login-brand,
.login-mobile-brand {
  display: flex;
  align-items: center;
  gap: 12px;
}

.login-brand {
  position: relative;
  z-index: 1;
  flex: 0 0 auto;
}

.login-brand__mark {
  display: grid;
  place-items: center;
  width: 42px;
  height: 42px;
  flex: 0 0 42px;
  color: #fff;
  font-size: 20px;
  background: linear-gradient(135deg, #3b82f6 0%, #1d4ed8 100%);
  border-radius: 13px;
  box-shadow: 0 10px 24px rgba(37, 99, 235, .35), inset 0 1px 0 rgba(255, 255, 255, .25);
}

.login-brand__copy strong,
.login-brand__copy span {
  display: block;
}

.login-brand__copy strong {
  color: #fff;
  font-size: 17px;
  font-weight: 700;
  letter-spacing: -.01em;
}

.login-brand__copy span {
  margin-top: 2px;
  color: rgba(191, 219, 254, .68);
  font-size: 11px;
  letter-spacing: .02em;
}

.login-art {
  position: relative;
  z-index: 1;
  flex: 1 1 auto;
  display: grid;
  place-items: center;
  min-height: 320px;
  margin: 10px 0;
  isolation: isolate;
}

.login-art__stars {
  position: absolute;
  inset: -16px;
  background-image:
    radial-gradient(circle, rgba(219, 234, 254, .7) 1px, transparent 1.4px),
    radial-gradient(circle, rgba(147, 197, 253, .42) 1px, transparent 1.5px);
  background-size: 74px 74px, 118px 118px;
  background-position: 12px 18px, 46px 62px;
  opacity: .42;
  mask-image: radial-gradient(circle at 50% 50%, #000 18%, transparent 78%);
  pointer-events: none;
}

.login-art__halo {
  position: absolute;
  border-radius: 50%;
  filter: blur(24px);
  pointer-events: none;
}

.login-art__halo--one {
  top: 12%;
  left: 6%;
  width: 290px;
  height: 290px;
  background: radial-gradient(circle, rgba(34, 211, 238, .34), transparent 68%);
}

.login-art__halo--two {
  right: 0;
  bottom: 4%;
  width: 320px;
  height: 320px;
  background: radial-gradient(circle, rgba(99, 102, 241, .44), transparent 68%);
}

.login-art__ring {
  position: absolute;
  border: 1px solid rgba(147, 197, 253, .18);
  border-radius: 50%;
  pointer-events: none;
}

.login-art__ring--one {
  width: 340px;
  height: 122px;
  border-color: rgba(125, 211, 252, .28);
  transform: rotate(-26deg);
}

.login-art__ring--two {
  width: 316px;
  height: 142px;
  border-color: rgba(165, 180, 252, .24);
  transform: rotate(34deg);
}

.login-art__ring--three {
  width: 388px;
  height: 96px;
  border-color: rgba(96, 165, 250, .14);
  transform: rotate(72deg);
}

.login-art__ring--one::after,
.login-art__ring--two::after {
  position: absolute;
  width: 8px;
  height: 8px;
  content: "";
  background: #bae6fd;
  border-radius: 50%;
  box-shadow: 0 0 14px 4px rgba(125, 211, 252, .5);
}

.login-art__ring--one::after {
  top: 16%;
  right: 9%;
}

.login-art__ring--two::after {
  bottom: 12%;
  left: 12%;
  background: #c7d2fe;
  box-shadow: 0 0 14px 4px rgba(165, 180, 252, .45);
}

.login-art__orb {
  position: relative;
  z-index: 2;
  display: block;
  width: 204px;
  height: 204px;
  background: radial-gradient(circle at 32% 28%, #e0f2fe 0%, #93c5fd 10%, #3b82f6 32%, #1d4ed8 55%, #0f2a6b 78%, #07112c 100%);
  border-radius: 50%;
  box-shadow:
    inset -26px -28px 52px rgba(2, 6, 23, .72),
    inset 10px 12px 24px rgba(219, 234, 254, .38),
    0 0 90px rgba(59, 130, 246, .42),
    0 28px 70px rgba(2, 6, 23, .55);
  animation: login-art-float 7s ease-in-out infinite;
}

.login-art__orb::before {
  position: absolute;
  top: 16%;
  left: 20%;
  width: 48%;
  height: 32%;
  content: "";
  background: radial-gradient(ellipse at center, rgba(255, 255, 255, .58), rgba(255, 255, 255, 0) 70%);
  border-radius: 50%;
  filter: blur(6px);
  transform: rotate(-24deg);
}

.login-art__orb::after {
  position: absolute;
  right: 14%;
  bottom: 12%;
  width: 45%;
  height: 30%;
  content: "";
  background: radial-gradient(ellipse, rgba(34, 211, 238, .36), transparent 70%);
  border-radius: 50%;
  filter: blur(10px);
}

.login-art__shard {
  position: absolute;
  border: 1px solid rgba(255, 255, 255, .16);
  background: linear-gradient(145deg, rgba(255, 255, 255, .15), rgba(147, 197, 253, .04));
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, .26), 0 20px 50px rgba(2, 6, 23, .25);
  backdrop-filter: blur(10px);
  pointer-events: none;
}

.login-art__shard--one {
  top: 12%;
  right: 4%;
  width: 112px;
  height: 146px;
  border-radius: 26px;
  transform: rotate(18deg) skewY(-6deg);
}

.login-art__shard--two {
  bottom: 10%;
  left: 2%;
  width: 94px;
  height: 94px;
  border-radius: 28px 28px 28px 8px;
  background: linear-gradient(140deg, rgba(255, 255, 255, .11), rgba(56, 189, 248, .06));
  transform: rotate(-22deg);
}

.login-art__spark {
  position: absolute;
  z-index: 3;
  display: block;
  width: 6px;
  height: 6px;
  background: #bfdbfe;
  border-radius: 50%;
  box-shadow: 0 0 12px 3px rgba(147, 197, 253, .45);
  animation: login-art-twinkle 4s ease-in-out infinite;
}

.login-art__spark--one {
  top: 16%;
  left: 18%;
}

.login-art__spark--two {
  top: 28%;
  right: 16%;
  width: 5px;
  height: 5px;
  animation-delay: 1.2s;
}

.login-art__spark--three {
  right: 26%;
  bottom: 18%;
  width: 4px;
  height: 4px;
  background: #c7d2fe;
  animation-delay: 2.1s;
}

.login-visual__footer {
  position: relative;
  z-index: 1;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex: 0 0 auto;
  margin-top: 24px;
  color: rgba(148, 163, 184, .46);
  font-size: 10.5px;
  letter-spacing: .03em;
}

.login-panel {
  display: flex;
  flex-direction: column;
  justify-content: center;
  min-width: 0;
  padding: 48px clamp(32px, 5vw, 64px);
  background:
    radial-gradient(circle at 100% 0%, rgba(37, 99, 235, .055), transparent 32%),
    #fff;
}

.login-form-wrap {
  width: 100%;
  max-width: 380px;
  margin: 0 auto;
}

.login-mobile-brand {
  display: none;
  flex: 0 0 auto;
}

.login-mobile-brand .login-brand__mark {
  width: 38px;
  height: 38px;
  flex-basis: 38px;
  border-radius: 11px;
}

.login-mobile-brand .login-brand__copy strong {
  color: var(--tb-color-text-strong, #101828);
}

.login-mobile-brand .login-brand__copy span {
  color: var(--tb-color-text-muted, #667085);
}

.login-mode-switch {
  position: relative;
  display: grid;
  grid-template-columns: 1fr 1fr;
  width: 100%;
  height: 46px;
  padding: 4px;
  background: #f2f5fa;
  border: 1px solid #e7ecf3;
  border-radius: 14px;
}

.login-mode-switch__indicator {
  position: absolute;
  top: 4px;
  left: 4px;
  width: calc(50% - 4px);
  height: calc(100% - 8px);
  background: #fff;
  border-radius: 10px;
  box-shadow: 0 2px 8px rgba(16, 24, 40, .08), 0 1px 2px rgba(16, 24, 40, .04);
  transition: transform 240ms var(--tb-ease-out, ease);
}

.login-mode-switch__indicator.is-register {
  transform: translateX(100%);
}

.login-mode-switch button {
  position: relative;
  z-index: 1;
  border: 0;
  border-radius: 10px;
  background: transparent;
  color: var(--tb-color-text-muted, #667085);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  transition: color var(--tb-motion-fast, 120ms) ease;
}

.login-mode-switch button.active {
  color: var(--tb-color-text-strong, #101828);
}

.login-mode-switch button:focus-visible {
  outline: 2px solid rgba(37, 99, 235, .3);
  outline-offset: 2px;
}

.login-heading {
  margin: 28px 0 22px;
}

.login-heading h1 {
  margin: 0;
  color: var(--tb-color-text-strong, #101828);
  font-size: 28px;
  font-weight: 700;
  line-height: 1.2;
  letter-spacing: -.025em;
}

.login-heading p {
  margin: 8px 0 0;
  color: var(--tb-color-text-muted, #667085);
  font-size: 13px;
  line-height: 1.6;
}

.login-form :deep(.el-form-item) {
  margin-bottom: 18px;
}

.login-form :deep(.el-form-item__label) {
  height: auto;
  padding: 0 0 7px;
  color: var(--tb-color-text, #344054);
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.3;
}

.login-form :deep(.el-input__wrapper) {
  min-height: 46px;
  padding: 1px 14px;
  background: #f8fafc;
  border-radius: 12px;
  box-shadow: 0 0 0 1px #e4e7ec inset;
  transition: background-color 140ms ease, box-shadow 140ms ease;
}

.login-form :deep(.el-input__wrapper:hover) {
  background: #fff;
  box-shadow: 0 0 0 1px #cbd5e1 inset;
}

.login-form :deep(.el-input__wrapper.is-focus) {
  background: #fff;
  box-shadow: 0 0 0 1px var(--tb-color-primary, #2563eb) inset, 0 0 0 4px rgba(37, 99, 235, .11);
}

.login-form :deep(.el-input__inner) {
  color: var(--tb-color-text-strong, #101828);
  font-size: 14px;
}

.login-form :deep(.el-input__prefix-inner) {
  color: var(--tb-color-text-placeholder, #98a2b3);
}

.login-field-hint {
  display: block;
  width: 100%;
  margin-top: 6px;
  color: var(--tb-color-text-placeholder, #98a2b3);
  font-size: 11.5px;
}

.login-feedback {
  margin: -2px 0 14px;
  border: 0;
  border-radius: 10px;
}

.login-feedback :deep(.el-alert__title) {
  line-height: 1.5;
}

.login-submit {
  width: 100%;
  min-height: 48px;
  margin-top: 4px;
  color: #fff;
  font-size: 14px;
  font-weight: 600;
  letter-spacing: .01em;
  border: 0;
  border-radius: 12px;
  background: linear-gradient(135deg, #2563eb 0%, #1d4ed8 100%);
  box-shadow: 0 12px 24px rgba(37, 99, 235, .22), inset 0 1px 0 rgba(255, 255, 255, .16);
  transition: transform 140ms ease, box-shadow 180ms ease, filter 140ms ease;
}

.login-submit:hover:not(.is-disabled) {
  filter: brightness(1.04);
  transform: translateY(-1px);
  box-shadow: 0 14px 28px rgba(37, 99, 235, .28), inset 0 1px 0 rgba(255, 255, 255, .16);
}

.login-submit:active:not(.is-disabled) {
  transform: translateY(0);
  box-shadow: 0 8px 18px rgba(37, 99, 235, .22);
}

.login-submit .el-icon {
  margin-left: 6px;
  transition: transform 140ms ease;
}

.login-submit:hover:not(.is-disabled) .el-icon {
  transform: translateX(2px);
}

.login-footnote {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  margin: 18px 0 0;
  color: var(--tb-color-text-placeholder, #98a2b3);
  font-size: 12px;
  line-height: 1.5;
}

.login-footnote .el-icon {
  font-size: 13px;
}

@keyframes login-card-in {
  from {
    opacity: 0;
    transform: translateY(16px) scale(.988);
  }
  to {
    opacity: 1;
    transform: translateY(0) scale(1);
  }
}

@keyframes login-art-float {
  0%,
  100% {
    transform: translateY(0);
  }
  50% {
    transform: translateY(-10px);
  }
}

@keyframes login-art-twinkle {
  0%,
  100% {
    opacity: .35;
    transform: scale(.8);
  }
  50% {
    opacity: 1;
    transform: scale(1.15);
  }
}

@media (max-height: 760px) and (min-width: 961px) {
  .login-page {
    padding: 20px;
  }

  .login-card {
    min-height: min(620px, calc(100dvh - 40px));
  }

  .login-visual {
    padding: 28px;
  }

  .login-panel {
    padding-top: 32px;
    padding-bottom: 32px;
  }

  .login-art {
    min-height: 250px;
    margin: 2px 0;
  }

  .login-art__orb {
    width: 168px;
    height: 168px;
  }

  .login-art__ring--one {
    width: 286px;
  }

  .login-art__ring--two {
    width: 266px;
  }

  .login-art__ring--three {
    width: 326px;
  }

  .login-heading {
    margin: 22px 0 18px;
  }

  .login-form :deep(.el-form-item) {
    margin-bottom: 14px;
  }
}

@media (max-width: 960px) {
  .login-card {
    grid-template-columns: 1fr;
    width: min(520px, 100%);
    min-height: 0;
  }

  .login-visual {
    display: none;
  }

  .login-panel {
    padding: 36px clamp(24px, 6vw, 56px);
  }

  .login-mobile-brand {
    display: flex;
    margin-bottom: 26px;
  }
}

@media (max-width: 520px) {
  .login-page {
    padding: 0;
    background: #fff;
  }

  .login-backdrop {
    display: none;
  }

  .login-card {
    width: 100%;
    min-height: 100dvh;
    border: 0;
    border-radius: 0;
    box-shadow: none;
  }

  .login-panel {
    justify-content: flex-start;
    padding: max(28px, env(safe-area-inset-top)) 22px calc(28px + env(safe-area-inset-bottom));
  }

  .login-mobile-brand {
    margin-bottom: 24px;
  }

  .login-heading {
    margin: 22px 0 18px;
  }

  .login-heading h1 {
    font-size: 24px;
  }

  .login-mode-switch {
    height: 44px;
  }

  .login-submit {
    min-height: 46px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .login-card,
  .login-art__orb,
  .login-art__spark,
  .login-mode-switch__indicator,
  .login-submit,
  .login-submit .el-icon {
    animation: none !important;
    transition: none !important;
  }
}
</style>
