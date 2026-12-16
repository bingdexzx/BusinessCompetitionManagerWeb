<template>
  <div class="dm-hub page">
    <component :is="managerComponent" v-if="isManagerType" :cid="cid" :key="type" />
    <el-card v-else-if="legacyType" shadow="never" class="legacy-card">
      <el-empty :image-size="72" :description="legacyDescription">
        <router-link
          :to="{ name: 'competition-dynamic-data', params: { cid }, query: { type: legacyType.type } }"
        >
          <el-button type="primary">前往该类型数据</el-button>
        </router-link>
      </el-empty>
    </el-card>
    <div v-else class="placeholder">
      <PageHeader :title="title" />
    </div>
  </div>
</template>

<script setup lang="ts">
// 一次性创建异步组件引用，避免 computed 每次生成新组件类型导致卸载重挂载/loading 死循环
import { computed, defineAsyncComponent, type Component } from "vue";
import PageHeader from '@/components/common/PageHeader.vue'
import { useRoute } from "vue-router";

defineProps<{ cid: string }>();

// 子模块入口在左侧「数据管理」子菜单里，这里只按 ?type= 渲染对应模块
const route = useRoute();

const SUB_MODULE_TITLES: Record<string, string> = {
  maps: "地图管理",
};

/** 已迁入动态类型的旧入口：提示跳转，不再渲染旧固定表页面 */
const LEGACY_PAGE_TYPES: Record<string, { type: string; label: string }> = {
  materials: { type: "materials", label: "原料" },
  parts: { type: "parts", label: "零件" },
  products: { type: "products", label: "产品" },
  infrastructures: { type: "infrastructures", label: "基建" },
  "tech-tree": { type: "tech_nodes", label: "科技树" },
  fuels: { type: "fuels", label: "燃料" },
  vehicles: { type: "vehicles", label: "载具" },
  warehouses: { type: "warehouses", label: "仓库" },
  "production-lines": { type: "production_lines", label: "生产线" },
};

const type = computed(() => {
  const q = route.query?.type;
  const t = typeof q === "string" ? q : "";
  return t || "maps";
});
const title = computed(
  () => SUB_MODULE_TITLES[type.value] || "数据管理",
);
const legacyType = computed(
  () => LEGACY_PAGE_TYPES[type.value] || null,
);
const legacyDescription = computed(
  () => `${legacyType.value?.label || "该数据"}已迁移为动态数据，请在左侧“数据管理”中选择对应类型维护`,
);

const MANAGER_COMPONENTS: Record<string, Component> = {
  // 地图管理在枢纽内切换，保持顶部菜单常驻
  maps: defineAsyncComponent(() => import("./MapsManager.vue")),
};

const MANAGER_TYPES = Object.keys(MANAGER_COMPONENTS);

const isManagerType = computed(() => MANAGER_TYPES.includes(type.value));

const managerComponent = computed(
  () => MANAGER_COMPONENTS[type.value] as Component | undefined,
);

</script>

<style scoped>
/* 子模块入口在左侧「数据管理」子菜单，这里只负责渲染当前模块 */
.dm-hub {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.placeholder {
  padding: 24px;
}
.placeholder p {
  font-size: var(--font-base);
  color: var(--color-text-secondary);
}
.legacy-card {
  padding: 24px 0;
}
</style>
