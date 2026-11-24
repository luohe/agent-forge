import { IS_DEV } from '@/config'

/**
 * 部署环境里控制面重新部署会清掉本地装出来的插件运行时，先不展示工作空间安装入口，
 * 包括安装按钮、拖放和本地包选择。本地开发不受这次部署影响，入口保持可用。
 * 内部目录的上传和安装不走这个入口。接口保持可用。
 */
export const showPluginInstallButton = IS_DEV
