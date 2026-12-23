declare module "jsdom" {
  export class JSDOM {
    constructor(
      html?: string,
      options?: {
        url?: string;
        runScripts?: string;
        pretendToBeVisual?: boolean;
      }
    );
    window: any;
  }
}
