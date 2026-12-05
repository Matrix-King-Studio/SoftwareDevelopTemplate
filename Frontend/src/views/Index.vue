<template>
  <div class="home-page">
    <section class="hero-section">
      <div class="container hero-content">
        <p class="hero-eyebrow">LANGUAGE · COGNITION · EXPLORATION</p>
        <h1 class="hero-title">语言与认知，值得被持续探索</h1>
        <p class="hero-subtitle">
          AppTemplate 为语言认知研究提供清晰的起点，当前开放基础账号与个人资料能力。
        </p>
        <div class="hero-actions">
          <router-link to="/signup_login" class="btn btn-primary">创建账号</router-link>
          <a href="#features" class="btn btn-secondary">查看基础能力</a>
        </div>
      </div>
    </section>

    <section class="user-section">
      <div class="container">
        <UserProfile />
      </div>
    </section>

    <section id="features" class="features-section">
      <div class="container">
        <div class="section-header">
          <h2>从可靠的基础能力开始</h2>
          <p>账号体系与通用交互已就绪，研究场景和工具可以在此基础上继续构建。</p>
        </div>

        <div class="features-grid">
          <article class="feature-card">
            <span class="feature-tag">01</span>
            <h3>账号注册与登录</h3>
            <p>通过统一的账号入口创建账户并安全登录。</p>
          </article>
          <article class="feature-card">
            <span class="feature-tag">02</span>
            <h3>个人资料</h3>
            <p>登录后查看当前账户的基础资料和会话状态。</p>
          </article>
          <article class="feature-card">
            <span class="feature-tag">03</span>
            <h3>令牌认证</h3>
            <p>账号请求使用 JWT 令牌，并支持刷新登录状态。</p>
          </article>
          <article class="feature-card">
            <span class="feature-tag">04</span>
            <h3>统一 API 请求</h3>
            <p>请求、响应和错误处理使用一致的接口层。</p>
          </article>
          <article class="feature-card">
            <span class="feature-tag">05</span>
            <h3>请求追踪</h3>
            <p>请求携带 Trace ID，便于前后端关联排查问题。</p>
          </article>
          <article class="feature-card">
            <span class="feature-tag">06</span>
            <h3>测试与部署基础</h3>
            <p>提供测试、生产构建脚本和 GitHub Actions 部署工作流。</p>
          </article>
        </div>
      </div>
    </section>

    <section class="cta-section">
      <div class="container cta-content">
        <h2>准备好开始探索了吗？</h2>
        <p>创建 AppTemplate 账号，进入当前体验入口。</p>
        <router-link to="/signup_login" class="btn btn-primary btn-large">创建账号</router-link>
      </div>
    </section>

    <footer class="home-footer">
      <div class="container">
        <p>&copy; 2026 AppTemplate</p>
      </div>
    </footer>
  </div>
</template>

<script setup lang="ts">
import UserProfile from '@/components/account/UserProfile.vue'
</script>

<style scoped>
.home-page {
  min-height: 100%;
}

.container {
  width: 100%;
  max-width: 1200px;
  margin: 0 auto;
  padding: 0 var(--spacing-lg);
}

.hero-section {
  padding: 4.6rem 0 3.4rem;
  border-bottom: 1px solid var(--color-border);
  background: linear-gradient(130deg, #f9fbff 0%, #eef4ff 55%, #eaf6f2 100%);
}

.hero-content {
  text-align: center;
}

.hero-eyebrow {
  display: inline-block;
  margin: 0 0 var(--spacing-md);
  padding: 0.3rem 0.75rem;
  border-radius: 999px;
  border: 1px solid rgba(15, 104, 216, 0.2);
  color: #0b5fc8;
  background: rgba(15, 104, 216, 0.06);
  font-size: 0.9rem;
}

.hero-title {
  margin: 0;
  font-size: clamp(2rem, 4.6vw, 3.6rem);
  line-height: 1.12;
  color: #0d2748;
}

.hero-subtitle {
  max-width: 680px;
  margin: var(--spacing-md) auto 0;
  font-size: 1.08rem;
  color: var(--color-text-secondary);
}

.hero-actions {
  margin-top: var(--spacing-xl);
  display: flex;
  gap: var(--spacing-md);
  justify-content: center;
  flex-wrap: wrap;
}

.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 132px;
  border-radius: 12px;
  padding: 0.66rem 1.2rem;
  text-decoration: none;
  font-weight: var(--font-weight-medium);
  transition: all var(--transition-fast);
}

.btn-primary {
  color: #fff;
  border: 1px solid transparent;
  background: linear-gradient(135deg, var(--color-primary), #0b83b8);
  box-shadow: var(--shadow-md);
}

.btn-primary:hover {
  transform: translateY(-2px);
  box-shadow: var(--shadow-lg);
}

.btn-secondary {
  color: #0b5fc8;
  border: 1px solid rgba(15, 104, 216, 0.35);
  background-color: rgba(255, 255, 255, 0.8);
}

.btn-secondary:hover {
  border-color: var(--color-primary);
  background-color: rgba(15, 104, 216, 0.08);
}

.btn-large {
  padding: 0.82rem 1.35rem;
}

.user-section {
  padding: 2.5rem 0 1.25rem;
}

.features-section {
  padding: 2.2rem 0 4rem;
}

.section-header {
  text-align: center;
  margin-bottom: 1.6rem;
}

.section-header h2 {
  margin: 0;
  font-size: clamp(1.6rem, 3.1vw, 2.3rem);
  color: #102c4f;
}

.section-header p {
  margin: 0.65rem 0 0;
  color: var(--color-text-secondary);
}

.features-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: var(--spacing-md);
}

.feature-card {
  position: relative;
  border: 1px solid var(--color-border);
  border-radius: var(--border-radius-lg);
  background-color: rgba(255, 255, 255, 0.9);
  padding: 1.2rem;
  box-shadow: var(--shadow-sm);
  transition: all var(--transition-fast);
}

.feature-card:hover {
  transform: translateY(-4px);
  border-color: rgba(15, 104, 216, 0.35);
  box-shadow: var(--shadow-md);
}

.feature-tag {
  display: inline-block;
  margin-bottom: 0.7rem;
  font-size: 0.78rem;
  font-weight: var(--font-weight-bold);
  letter-spacing: 0.04em;
  color: #0c67cc;
  background-color: rgba(15, 104, 216, 0.11);
  border-radius: 999px;
  padding: 0.18rem 0.56rem;
}

.feature-card h3 {
  margin: 0;
  font-size: 1.05rem;
  color: var(--color-text-primary);
}

.feature-card p {
  margin: 0.6rem 0 0;
  color: var(--color-text-secondary);
  font-size: 0.96rem;
}

.cta-section {
  color: #fff;
  background: linear-gradient(125deg, #0f68d8 0%, #0e8bb7 100%);
}

.cta-content {
  text-align: center;
  padding: 3.2rem var(--spacing-lg);
}

.cta-content h2 {
  margin: 0;
  font-size: clamp(1.55rem, 3.2vw, 2.3rem);
}

.cta-content p {
  margin: 0.8rem 0 1.4rem;
  color: rgba(255, 255, 255, 0.9);
}

.cta-content .btn-primary {
  background: #fff;
  color: #0f68d8;
}

.home-footer {
  border-top: 1px solid var(--color-border);
  background: rgba(255, 255, 255, 0.7);
}

.home-footer p {
  margin: 0;
  text-align: center;
  color: var(--color-text-secondary);
  padding: var(--spacing-lg) 0;
  font-size: 0.92rem;
}

@media (max-width: 768px) {
  .container {
    padding: 0 var(--spacing-md);
  }

  .hero-section {
    padding: 3.4rem 0 2.4rem;
  }

  .hero-actions {
    flex-direction: column;
  }

  .btn {
    width: 100%;
  }

  .cta-content {
    padding: 2.6rem var(--spacing-md);
  }
}
</style>
