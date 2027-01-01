import http from './http'
export interface CustomSkill {
  id: string; name: string; description: string; revision: number; enabled: boolean;
  instructions?: string; users?: string[]; roles?: string[]
}
export type SkillForm = Omit<CustomSkill,'id'> 
export const customSkills = {
  list: async (usable=false) => (await http.get<{items: CustomSkill[]}>('/platform/skills' + (usable?'?usable=true':''))).data.items,
  create: async (body: SkillForm) => (await http.post<CustomSkill>('/platform/skills',body)).data,
  update: async (id: string, body: SkillForm) => (await http.put<CustomSkill>('/platform/skills/'+id,body)).data,
  disable: async (id: string) => (await http.delete('/platform/skills/'+id)).data,
}
