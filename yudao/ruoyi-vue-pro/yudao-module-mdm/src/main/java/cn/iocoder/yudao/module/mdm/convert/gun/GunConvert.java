package cn.iocoder.yudao.module.mdm.convert.gun;

import cn.iocoder.yudao.framework.common.pojo.PageResult;
import cn.iocoder.yudao.module.mdm.controller.admin.gun.vo.GunRespVO;
import cn.iocoder.yudao.module.mdm.controller.admin.gun.vo.GunSaveReqVO;
import cn.iocoder.yudao.module.mdm.controller.admin.gun.vo.GunSimpleRespVO;
import cn.iocoder.yudao.module.mdm.dal.dataobject.gun.GunDO;
import org.mapstruct.Mapper;
import org.mapstruct.factory.Mappers;

import java.util.List;

@Mapper
public interface GunConvert {

    GunConvert INSTANCE = Mappers.getMapper(GunConvert.class);

    GunDO convert(GunSaveReqVO bean);

    GunRespVO convert(GunDO bean);

    List<GunRespVO> convertList(List<GunDO> list);

    PageResult<GunRespVO> convertPage(PageResult<GunDO> page);

    GunSimpleRespVO convertSimple(GunDO bean);

    List<GunSimpleRespVO> convertSimpleList(List<GunDO> list);

}
