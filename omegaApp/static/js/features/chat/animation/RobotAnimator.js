import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import SceneManager from './SceneManager.js';

class RobotAnimator {
    constructor(button) {
        this.button = button;
        this.sceneManager = new SceneManager();
        this.canvas = this.sceneManager.getDomElement();
        this.frame = null;
        this.active = false;
        this.clock = new THREE.Clock();
        this.ready = new GLTFLoader().loadAsync('/static/models/talking.glb').then(gltf => {
            const model = gltf.scene;
            const box = new THREE.Box3().setFromObject(model);
            const size = box.getSize(new THREE.Vector3());
            model.scale.setScalar(0.8 / Math.max(size.x, size.y, size.z, 0.01));
            model.position.sub(new THREE.Box3().setFromObject(model).getCenter(new THREE.Vector3()));
            this.sceneManager.addToScene(model);
            this.mixer = new THREE.AnimationMixer(model);
            if (gltf.animations[0]) this.mixer.clipAction(gltf.animations[0]).play();
            this.refresh();
        }).catch(() => { this.failed = true; this.refresh(); });
        document.addEventListener('visibilitychange', () => this.refresh());
    }

    setActiveState(active) {
        this.active = active;
        this.refresh();
    }

    refresh() {
        cancelAnimationFrame(this.frame);
        if (!this.active || this.failed || !this.mixer || document.hidden) {
            this.button.textContent = 'צ׳אט';
            return;
        }
        this.button.replaceChildren(this.canvas);
        this.clock.start();
        const render = () => {
            this.mixer.update(this.clock.getDelta());
            this.sceneManager.render();
            this.frame = requestAnimationFrame(render);
        };
        render();
    }
}

export default RobotAnimator;
