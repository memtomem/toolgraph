// The mapper's work folder; see ../work.py.
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
export const WORK = path.resolve(process.env.EFFECT_MAPPER_WORK || path.join(here, '..', 'work'));
