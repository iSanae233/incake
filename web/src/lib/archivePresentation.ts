import type { Translate } from '../i18n'

 
export const archiveVersionLabel = (archive: string | null | undefined, t: Translate = zh => zh) => archive ? t('版本 ' + archive, 'Version ' + archive) : t('版本未提供', 'Version unavailable')
