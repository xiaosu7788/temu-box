<template>
  <div class="inventory-startup" aria-busy="true" aria-label="正在加载库存数据">
    <div class="inventory-startup__header">
      <div class="inventory-startup__identity">
        <span class="inventory-startup__icon inventory-skeleton" />
        <span class="inventory-startup__title inventory-skeleton" />
      </div>
      <span class="inventory-startup__action inventory-skeleton" />
    </div>

    <div class="inventory-startup__toolbar">
      <span class="inventory-startup__search inventory-skeleton" />
      <div class="inventory-startup__tools">
        <span class="inventory-startup__chip inventory-skeleton" />
        <span class="inventory-startup__chip inventory-startup__chip--short inventory-skeleton" />
      </div>
    </div>

    <div class="inventory-startup__panel">
      <div class="inventory-startup__row inventory-startup__row--head">
        <span v-for="col in 6" :key="col" class="inventory-startup__th inventory-skeleton" />
      </div>
      <div v-for="row in 9" :key="row" class="inventory-startup__row">
        <span
          v-for="col in 6"
          :key="col"
          class="inventory-startup__cell inventory-skeleton"
          :style="{ width: `${[68, 54, 72, 86, 64, 78][(row + col) % 6]}%` }"
        />
      </div>
    </div>
  </div>
</template>

<style scoped>
.inventory-startup {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 10px;
  min-height: 0;
  width: 100%;
}

.inventory-startup__header,
.inventory-startup__toolbar,
.inventory-startup__panel {
  background: var(--tb-color-surface, #fff);
  border: 1px solid var(--tb-color-border, #e4e7ec);
  border-radius: 14px;
  box-shadow: 0 1px 2px rgba(16, 24, 40, .03), 0 10px 28px rgba(16, 24, 40, .04);
}

.inventory-startup__header {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  min-height: 56px;
  padding: 8px 16px;
}

.inventory-startup__identity {
  display: flex;
  align-items: center;
  gap: 10px;
}

.inventory-startup__icon {
  width: 26px;
  height: 26px;
  border-radius: 8px;
}

.inventory-startup__title {
  width: 148px;
  height: 16px;
}

.inventory-startup__action {
  width: 70px;
  height: 30px;
  border-radius: 9px;
}

.inventory-startup__toolbar {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  min-height: 54px;
  padding: 8px 14px;
  border-radius: 12px;
}

.inventory-startup__search {
  width: min(360px, 46%);
  height: 32px;
  border-radius: 9px;
}

.inventory-startup__tools {
  display: flex;
  gap: 8px;
}

.inventory-startup__chip {
  width: 78px;
  height: 30px;
  border-radius: 9px;
}

.inventory-startup__chip--short {
  width: 58px;
}

.inventory-startup__panel {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
  padding: 0 16px 10px;
  overflow: hidden;
  border-radius: 12px;
}

.inventory-startup__row {
  display: grid;
  flex: 0 0 42px;
  grid-template-columns: 72px 1.4fr 1fr 1.4fr .9fr .8fr;
  align-items: center;
  gap: 20px;
  border-bottom: 1px solid var(--tb-color-border-subtle, #edf0f4);
}

.inventory-startup__row--head {
  flex-basis: 44px;
  background: #fbfcfe;
}

.inventory-startup__th {
  width: 64%;
  height: 12px;
}

.inventory-startup__cell {
  height: 13px;
}

.inventory-skeleton {
  display: block;
  background: linear-gradient(90deg, #eef2f7 25%, #f8fafc 37%, #eef2f7 63%);
  background-size: 400% 100%;
  animation: inventory-skeleton-shimmer 1.35s ease infinite;
}

@keyframes inventory-skeleton-shimmer {
  0% {
    background-position: 100% 50%;
  }
  100% {
    background-position: 0 50%;
  }
}

@media (max-width: 720px) {
  .inventory-startup__row {
    grid-template-columns: 48px 1.4fr 1fr 1.2fr;
    gap: 12px;
  }

  .inventory-startup__row > :nth-child(n + 5) {
    display: none;
  }
}

@media (prefers-reduced-motion: reduce) {
  .inventory-skeleton {
    animation: none;
  }
}
</style>
