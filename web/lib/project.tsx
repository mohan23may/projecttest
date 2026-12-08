"use client";
import { createContext, useContext } from "react";
import { Access, Project } from "./api";

export type ProjectContext = { project: Project; access: Access; can: (service: string | string[], action?: string) => boolean };
export const ProjectCtx = createContext<ProjectContext | null>(null);
export const useProject = () => useContext(ProjectCtx)!;
