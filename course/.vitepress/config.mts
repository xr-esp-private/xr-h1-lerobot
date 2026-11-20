import { defineConfig } from 'vitepress'

export default defineConfig({
  lang: 'zh-CN',
  title: 'XR H1 具身智能平台 实战课程',
  description: '双端架构：H1 整机采集 + PC 双臂示教训练，从配对到策略试跑的完整闭环',
  srcExclude: ['**/README.md'],
  ignoreDeadLinks: [/^https?:\/\/(localhost|192\.168\.)/],
  themeConfig: {
    sidebar: [
      {
        text: '目录',
        items: [
          { text: '课程首页', link: '/' },
          { text: '第 1 章：认识双端平台，打开工作台', link: '/01-getting-started' },
          { text: '第 2 章：部署形态与服务管理', link: '/02-deployment' },
          { text: '第 3 章：设备发现与配对', link: '/03-pairing' },
          { text: '第 4 章：整机采集与数据回看', link: '/04-capture' },
          { text: '第 5 章：双臂示教工作台', link: '/05-leader' },
          { text: '第 6 章：数据传输与训练', link: '/06-transfer-training' },
          { text: '第 7 章：模型下发与策略试跑', link: '/07-model-deploy' },
          { text: '第 8 章：架构与核心代码走读', link: '/08-architecture' },
          { text: 'API 接口参考', link: '/api-reference' },
        ],
      },
    ],
  },
})
