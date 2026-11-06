import type { StateCreator } from 'zustand'
import type { EnvironmentVariable } from '@/app/components/workflow-shared/types'

export type EnvVariableSliceShape = {
  environmentVariables: EnvironmentVariable[]
}

export const createEnvVariableSlice: StateCreator<EnvVariableSliceShape> = () => ({
  environmentVariables: [],
})
